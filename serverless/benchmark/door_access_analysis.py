"""Pre-specified secondary analysis for the complete native-door matched cohort.

Run only after primary and supplemental judgments have been collected and
validated by their respective frozen protocols. No primary data are replaced.
"""
from collections import Counter
import math
import numpy as np
from scipy.stats import f, spearmanr
from serverless.benchmark.stimuli import digest as door_digest
from serverless.benchmark.door_aware_review import VERSION as DOOR_VERSION, RESPONSE_SCHEMA
from serverless.cloud_benchmark.staged_pilot import digest as main_digest
from serverless.study.functional_rubric_v9 import VERSION as MAIN_VERSION

ROOMS = ('bedroom', 'living_room')
PREFERENCES = {'model_a': 1, 'tie': 0, 'model_b': -1}


def _pair_score(preferences):
    if len(preferences)!=2 or any(v not in PREFERENCES for v in preferences):
        raise ValueError('Exactly two side-corrected preferences are required per dimension')
    return sum(PREFERENCES[v] for v in preferences)/2


def matched_scores(primary_protocol, primary_results, door_manifest, private_sources, door_answers, *, expected_per_room=120):
    """Join the same physical room pair, not independent model-level totals.

    door_answers maps assignment ID to the exact validated response payload;
    the collection layer must verify isolated-context execution/receipts before
    passing answers here. Match scene IDs AND geometry digests across protocols.
    """
    if primary_protocol.get('rubricVersion')!=MAIN_VERSION or primary_results.get('rubricVersion')!=MAIN_VERSION or not primary_results.get('complete'):
        raise ValueError('Complete six-overview primary furniture review required')
    if primary_results.get('protocolSha256')!=main_digest(primary_protocol):
        raise ValueError('Primary result and frozen protocol differ')
    if door_manifest.get('version')!=DOOR_VERSION or private_sources.get('version')!=DOOR_VERSION or door_manifest.get('privateSourceSha256')!=door_digest(private_sources):
        raise ValueError('Door result source map is not the frozen native-door cohort')
    if door_manifest.get('profiles')!=['door_access'] or door_manifest.get('expectedPairs')!=2*expected_per_room or door_manifest.get('expectedJudgments')!=4*expected_per_room:
        raise ValueError('Door campaign target differs from the predeclared cohort')
    rows=[r for r in primary_results['pairs'] if r['profile']=='access' and r['baseline']=='infinigen_controlled']
    pairs={r['pairId']:r for r in rows}
    if len(rows)!=len(pairs) or Counter(r['roomType'] for r in rows)!=Counter({k:expected_per_room for k in ROOMS}):
        raise ValueError('Complete one-row-per-pair general-access cohort required')
    if set(pairs)!=set(private_sources['pairs']):
        raise ValueError('General and door comparisons must contain identical pairs')
    assignments=door_manifest['assignments']; indexed={r['assignmentId']:r for r in assignments}
    if len(indexed)!=len(assignments) or set(indexed)!=set(door_answers) or len(indexed)!=4*expected_per_room:
        raise ValueError('Complete unique door judgments required; do not score a partial cohort')
    results=[]; used=set(); physical={'soilie':set(),'infinigen_controlled':set()}
    for pair_id, general in sorted(pairs.items()):
        private=private_sources['pairs'][pair_id]
        if private['roomType']!=general['roomType']:
            raise ValueError('Matched-pair room type differs')
        for role, model in [('soilie','soilie'),('baseline','infinigen_controlled')]:
            a=primary_protocol['sceneProvenance'][pair_id+':'+role]; b=private[model]
            if (a['sceneId'],a['sceneSha256'])!=(b['sceneId'],b['sceneSha256']):
                raise ValueError('Matched physical room identity or geometry differs')
            if b['sceneId'] in physical[model]:raise ValueError('Secondary analysis requires one-to-one matched rooms within Infinigen comparisons')
            physical[model].add(b['sceneId'])
        sides=private['assignmentSides']; ids=private['assignmentIds']
        if len(ids)!=2 or len(set(ids))!=2 or set(ids)!=set(sides) or used.intersection(ids):
            raise ValueError('Exactly two exclusive counterbalanced door assignments required')
        used.update(ids); ordered=[]; orientations=set()
        for key in ids:
            side=sides[key]; a=indexed[key]; response=door_answers[key]
            if side['profile']!='door_access' or a['profile']!='door_access':raise ValueError('Wrong door profile')
            if (side['left'],side['right']) not in (('soilie','infinigen_controlled'),('infinigen_controlled','soilie')):raise ValueError('Invalid side order')
            orientations.add((side['left'],side['right']))
            if (set(response)!=set(RESPONSE_SCHEMA['required']) or response['winner'] not in ('left','right','tie') or any(not isinstance(response[k],str) or not response[k].strip() for k in ('leftExplanation','rightExplanation')) or not isinstance(response['uncertainty'],list) or any(not isinstance(x,str) for x in response['uncertainty'])):
                raise ValueError('Invalid validated door response payload')
            winner=response['winner']; ordered.append('tie' if winner=='tie' else 'model_a' if side[winner]=='soilie' else 'model_b')
        if len(orientations)!=2:raise ValueError('Missing reverse door orientation')
        g=general['preferences']; d=ordered
        results.append({'pairId':pair_id,'roomType':general['roomType'],'generalPreferences':g,'doorPreferences':d,
                        'generalScore':_pair_score(g),'doorScore':_pair_score(d)})
    if used!=set(indexed):raise ValueError('Unbound door assignment')
    return results


def _effect(values, in_group):
    a,b=[np.asarray(values)[in_group==k] for k in (0,1)]
    if min(len(a),len(b))<2:raise ValueError('At least two independent pairs per room type required')
    means=np.asarray([a.mean(),b.mean()]); df=len(a)+len(b)-2
    residual=(sum((a-means[0])**2)+sum((b-means[1])**2))/df
    var=residual*(1/len(a)+1/len(b))/4
    def stat(estimate):
        if var==0:return {'estimate':float(estimate),'F':None,'df1':1,'df2':df,'p':None,'reason':'Zero within-room-type residual variance'}
        F=float(estimate**2/var)
        return {'estimate':float(estimate),'F':F,'df1':1,'df2':df,'p':float(f.sf(F,1,df))}
    return stat(means.mean()),stat((means[1]-means[0])/2)


def analyze(rows, *, bootstrap_replicates=2000, seed=20261224):
    """2Ã—2 mixed ANOVA: dimension within pair, room type between pairs.

    With two within-pair levels, the dimension main effect and interaction are
    equivalent to tests on door-minus-general differences; room-type effect
    uses per-pair averages. Sphericity is automatic. Scores are ordinal-coded
    directional preferences, not calibrated latent quality or interval ratings.
    """
    if len({r['pairId'] for r in rows})!=len(rows):raise ValueError('Pairs are the unit of analysis')
    room=np.asarray([ROOMS.index(r['roomType']) for r in rows]);g=np.asarray([r['generalScore'] for r in rows],float);d=np.asarray([r['doorScore'] for r in rows],float)
    if any(x not in (-1,-.5,0,.5,1) for x in np.concatenate([g,d])):raise ValueError('Invalid paired directional score')
    dimension,interaction=_effect(d-g,room);_,room_type=_effect((d+g)/2,room)
    def rho(x,y):
        if len(set(x))<2 or len(set(y))<2:return None
        value=float(spearmanr(x,y).statistic)
        return value if math.isfinite(value) else None
    observed=rho(g,d);p=None if observed is None else float(spearmanr(g,d).pvalue)
    reps=[];rng=np.random.default_rng(seed);indices=[np.flatnonzero(room==k) for k in (0,1)]
    if observed is not None:
        for _ in range(bootstrap_replicates):
            sample=np.concatenate([rng.choice(i,len(i),replace=True) for i in indices]);v=rho(g[sample],d[sample]);
            if v is not None:reps.append(v)
    ci=None if not reps else [float(v) for v in np.quantile(reps,[.025,.975])]
    return {'pairs':len(rows),'scoreCoding':'SOILIE preference +1, tie 0, Infinigen preference -1; mean of two counterbalanced judgments per pair/dimension; retain raw preferences.',
            'spearman':{'rho':observed,'pApproximate':p,'stratifiedPairBootstrap95CI':ci,'validBootstrapReplicates':len(reps),'requestedBootstrapReplicates':bootstrap_replicates},
            'mixedANOVA':{'accessDimension':dimension,'roomType':room_type,'dimensionByRoomType':interaction,
                         'contrastCoding':'dimension estimate is door minus general; room and interaction estimates are half living-minus-bedroom effect-coded contrasts'},
            'meansByRoomType':{kind:{'n':int(sum(room==k)),'general':float(g[room==k].mean()),'door':float(d[room==k].mean())} for k,kind in enumerate(ROOMS)},
            'interpretation':'Secondary exploratory analysis of ordinal-coded directional preferences, matched pairs as independent units; association is not agreement or evidence of causal effects.'}
