"""Target eligibility for downward gap diagnostics, independent of geometry.

Mounting never removes an object's surface from another target's candidates.
Generic TVs/shelves remain eligible unless native attachment evidence says otherwise.
"""
ARCHITECTURE = frozenset({'wall', 'floor', 'ceiling', 'door', 'window', 'blinds',
    'curtain', 'opaque_window', 'wooden_wall', 'power_outlet', 'switch'})
MOUNTED = ARCHITECTURE | {'picture', 'painting', 'mirror', 'clock', 'ceiling_lamp',
    'pendant_lamp', 'pendant_light', 'ceiling_light', 'ceiling_fan', 'chandelier',
    'wall_lamp', 'wall_light', 'wall_sconce', 'wall_clock', 'wall_shelf', 'wall_art',
    'wall_hanging', 'wall_decoration'}
POLICY = 'downward-gap-targets-v3'
MOUNTED_PREFIXES = ('wall_mounted_', 'ceiling_mounted_')


def label_key(label):
    return label.lower().replace('-', '_').replace(' ', '_').split('.')[0]


def native_mount(record):
    tags = record.get('tags', record.get('sourceTags', []))
    if 'Semantics(ceiling-light)' in tags:
        return 'ceiling'
    if 'Semantics(wall-decoration)' in tags:
        return 'wall'
    parents = {tag for relation in record.get('relations', [])
               for tag in relation.get('relation', {}).get('parent_tags', [])}
    # Preserve the native solver's support precedence for mixed relations.
    if 'Subpart(support)' not in parents:
        for mount in ('wall', 'ceiling'):
            if f'Subpart({mount})' in parents:
                return mount
    return None


def native_export(scene):
    provenance = scene.get('provenance', {})
    return (scene.get('schemaVersion') == 2
            and scene.get('model') in {'infinigen', 'infinigen_controlled'}
            and scene.get('stage') == 'original-final-coarse'
            and bool(provenance.get('stateSha256')) and bool(provenance.get('blenderVersion'))
            and bool(provenance.get('exporterSha256') or provenance.get('commit') or provenance.get('roomId')))


def gap_eligible(item, scene=None):
    label = label_key(item['label'])
    if label in MOUNTED or label.startswith(MOUNTED_PREFIXES):
        return False
    if item.get('supportMount') in {'wall', 'ceiling'} or native_mount(item):
        return False
    # Only the native exporter defines this flag as attachment evidence. An
    # arbitrary unsupported flag cannot improve another model's box results.
    return not (scene and native_export(scene) and item.get('supportEligible') is False)


def support_contacts(scene):
    """Export the eligible target samples while preserving their support surface IDs."""
    return [dict(id=obj['id'], label=obj['label'], **obj['support'])
            for obj in scene['objects'] if obj.get('support') and gap_eligible(obj, scene)]
