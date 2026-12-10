"""Read-only, in-memory access to the pinned private review gallery.

Orders are neutral per-room orientations, not treatment labels or presentation
numbers (different dimensions may assign the same orientation different numbers).
No protocol, original image, answer, or credential is exposed in gallery metadata.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import re
from threading import RLock

from serverless.cloud_benchmark.review_r2 import BUCKET, sha
from serverless.cloud_benchmark.staged_pilot import digest, delivery_prompt
from serverless.cloud_benchmark.review_provider import compose_chatgpt_message, validate_protocol_execution
from serverless.cloud_benchmark.watch_review import PROFILES, WatchIndex


def _path(value):
    # R2 paths use POSIX separators even on Windows. Reject alternate spellings
    # rather than allowing platform path normalization to conceal a traversal.
    if (not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_./-]+', value)
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise ValueError('Unsafe gallery artifact path')
    return value


class Gallery:
    """Construct with a Vault and parsed final-review-preparation.json receipt.

    ``pairs`` contains stable opaque IDs and filter metadata. ``image(id, 0|1)``
    returns an original packet PNG; ``message(id, order, profile)`` returns its
    exact frozen message. At most 16 MiB of PNGs is retained, with all cache and
    lazy protocol access serialized so concurrent HTTP clients cannot multiply
    outstanding downloads. This object never writes cloud or local artifacts.
    """
    CACHE_BYTES = 16 * 1024 * 1024

    def __init__(self, vault, receipt):
        self._vault = vault
        self._lock = RLock()
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._protocol = None
        self._source_scenes = None
        self._front_reports = OrderedDict()
        protocol_sha = receipt['protocolSha256']
        if (not re.fullmatch(r'[a-f0-9]{64}', protocol_sha)
                or receipt['bucket'] != BUCKET or receipt['owner'] != vault.owner
                or receipt['prefix'] != vault.prefix
                or vault.prefix != 'reviews/' + protocol_sha + '/'):
            raise ValueError('Gallery receipt identity differs')
        vault.check_owner()
        raw = vault.get(vault.prefix + 'sealed.json')
        if sha(raw) != receipt['sealedManifestSha256']:
            raise ValueError('Pinned gallery seal differs')
        seal = json.loads(raw)
        if seal['owner'] != vault.owner:
            raise ValueError('Sealed gallery owner differs')
        self._files = {}
        for item in seal['files']:
            name = _path(item['path'])
            if (name in self._files or 'key' in item or type(item['bytes']) is not int
                    or item['bytes'] < 0 or not re.fullmatch(r'[a-f0-9]{64}', item['sha256'])):
                raise ValueError('Invalid sealed gallery artifact')
            self._files[name] = dict(item)
        watch_pin = receipt['watchIndex']
        if watch_pin['key'] != vault.prefix + 'watch-index.json':
            raise ValueError('Watch index escaped gallery')
        raw = vault.get(watch_pin['key'])
        if len(raw) != watch_pin['bytes'] or sha(raw) != watch_pin['sha256']:
            raise ValueError('Pinned gallery watch index differs')
        self._index = WatchIndex(json.loads(raw), protocol_sha)
        if (len(self._index.pairs) != receipt['verifiedPairs']
                or len(self._index.rows) != receipt['assignments']):
            raise ValueError('Gallery campaign counts differ')
        self._packets = json.loads(self._fetch('packets/index.json'))
        if set(self._packets) != set(self._index.rows):
            raise ValueError('Gallery packet assignments differ')
        self._rooms = {}
        pairs = []
        for pair_id in sorted(self._index.pairs):
            rows = [self._index.rows[key] for key in self._index.pairs[pair_id]]
            anchor = next(row for row in rows if row['profile'] == 'relationships' and row['presentation'] == 1)
            first = self._packets[anchor['assignmentId']]
            sides = (first['leftPanelSha256'], first['rightPanelSha256'])
            if sides[0] == sides[1]:
                raise ValueError('Gallery room has identical sides')
            assignments, images = {}, {}
            for row in rows:
                packet = self._packets[row['assignmentId']]
                self._validate_packet(packet)
                orientation = (packet['leftPanelSha256'], packet['rightPanelSha256'])
                if orientation not in (sides, sides[::-1]):
                    raise ValueError('Gallery room panels differ across dimensions')
                order = 0 if orientation == sides else 1
                if (order, row['profile']) in assignments:
                    raise ValueError('Gallery lacks both orientations for each dimension')
                assignments[order, row['profile']] = row['assignmentId']
                identity = (packet['file'], packet['imageSha256'])
                if order in images and images[order] != identity:
                    raise ValueError('Gallery image changes across dimensions')
                images[order] = identity
            if len(assignments) != 10 or set(images) != {0, 1} or images[0] == images[1]:
                raise ValueError('Gallery room orientations are incomplete')
            opaque = sha(pair_id.encode('utf-8'))
            self._rooms[opaque] = assignments, images
            pairs.append({'id': opaque, 'baseline': anchor['baseline'], 'roomType': anchor['roomType']})
        self.pairs = pairs
        self.metadata = {'protocolSha256': protocol_sha,
                         'sealedManifestSha256': receipt['sealedManifestSha256'],
                         'pairCount': len(pairs), 'assignmentCount': len(self._index.rows),
                         'profiles': list(PROFILES), 'orders': [0, 1],
                         'cloudWrites': 0, 'reviewCalls': 0}

    def _fetch(self, name):
        name = _path(name)
        item = self._files[name]
        raw = self._vault.get(self._vault.prefix + 'artifacts/' + name)
        if len(raw) != item['bytes'] or sha(raw) != item['sha256']:
            raise ValueError('Gallery artifact checksum differs')
        return raw

    def _validate_packet(self, packet):
        for field, checksum in (('file', 'imageSha256'), ('leftPanel', 'leftPanelSha256'),
                                ('rightPanel', 'rightPanelSha256')):
            name = _path(packet[field])
            if (not name.startswith('packets/' if field == 'file' else 'panels/')
                    or not name.endswith('.png') or self._files[name]['sha256'] != packet[checksum]):
                raise ValueError('Gallery packet binding differs from seal')

    def _room(self, pair_id, order):
        if type(order) is not int or order not in (0, 1):
            raise ValueError('Gallery order must be 0 or 1')
        if not isinstance(pair_id, str):
            raise KeyError('Unknown gallery pair')
        return self._rooms[pair_id]

    def image(self, pair_id, order):
        """Return exactly one pinned packet PNG; never synthesize a reversal."""
        _, images = self._room(pair_id, order)
        name, checksum = images[order]
        with self._lock:
            if name in self._cache:
                self._cache.move_to_end(name)
                return self._cache[name]
            raw = self._fetch(name)
            if sha(raw) != checksum or not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('Gallery image is not the pinned PNG')
            if len(raw) <= self.CACHE_BYTES:
                while self._cache and self._cache_bytes + len(raw) > self.CACHE_BYTES:
                    self._cache_bytes -= len(self._cache.popitem(last=False)[1])
                self._cache[name] = raw
                self._cache_bytes += len(raw)
            return raw

    def _load_protocol(self):
        protocol = json.loads(self._fetch('protocol.json'))
        protocol_sha = self.metadata['protocolSha256']
        if (digest(protocol) != protocol_sha
                or json.loads(self._fetch('protocol-sha256.json'))['sha256'] != protocol_sha
                or digest(json.loads(self._fetch('private/retained-room-function.json')))
                != protocol['retainedRoomFunctionSha256']):
            raise ValueError('Gallery protocol identity differs')
        validate_protocol_execution(protocol)
        if protocol.get('stage') != 'full_counterbalanced' or protocol.get('fullCampaignAuthorized') is not True:
            raise ValueError('Gallery requires a frozen full review')
        audit = json.loads(self._fetch('diagram-audit.json'))
        preflight = json.loads(self._fetch('preflight.json'))
        if (audit.get('passed') is not True or audit.get('protocolSha256') != protocol_sha
                or preflight.get('passed') is not True or preflight.get('protocolSha256') != protocol_sha
                or preflight.get('packetIndexSha256') != digest(self._packets)):
            raise ValueError('Gallery frozen audits differ')
        assignments = {row['assignmentId']: row for row in protocol['assignments']}
        if len(assignments) != len(protocol['assignments']) or set(assignments) != set(self._index.rows):
            raise ValueError('Gallery protocol assignments differ')
        for key, watch in self._index.rows.items():
            if any(assignments[key].get(field) != value for field, value in watch.items()):
                raise ValueError('Gallery protocol routing differs')
        reviewers = {row['reviewerId']: row for row in protocol['reviewers']}
        if len(reviewers) != len(protocol['reviewers']):
            raise ValueError('Duplicate gallery reviewer')
        return protocol, assignments, reviewers

    def message(self, pair_id, order, profile):
        """Return original composer output for this exact dimension and side."""
        assignments, _ = self._room(pair_id, order)
        if not isinstance(profile, str) or profile not in PROFILES:
            raise ValueError('Unknown gallery profile')
        with self._lock:
            if self._protocol is None:
                self._protocol = self._load_protocol()
            protocol, rows, reviewers = self._protocol
            row = rows[assignments[order, profile]]
            return compose_chatgpt_message(protocol, reviewers[row['reviewerId']], delivery_prompt(protocol, row))

    def reviewer_prompts(self):
        """Expose frozen instructions to the local operator, without delivering a task.

        Read the sealed protocol rather than importing today's rubric modules:
        historical campaigns must display exactly what their reviewers received.
        The full catalog is operator context; it is not appended to judge messages.
        """
        with self._lock:
            if self._protocol is None:
                self._protocol = self._load_protocol()
            protocol, assignments, reviewers = self._protocol
            catalog = protocol.get('referenceCatalog')
            if catalog is not None and digest(catalog) != protocol.get('referenceCatalogSha256'):
                raise ValueError('Gallery reference catalog checksum differs')
            counts = dict.fromkeys(reviewers, 0)
            for row in assignments.values():
                reviewer = reviewers.get(row['reviewerId'])
                if reviewer is None or reviewer.get('profile') != row['profile']:
                    raise ValueError('Gallery reviewer allocation differs')
                counts[row['reviewerId']] += 1
            result = []
            for key, reviewer in sorted(reviewers.items()):
                if not counts[key]:
                    raise ValueError('Gallery reviewer has no allocated judgments')
                for text, checksum in (('reviewPrompt', 'promptHash'), ('systemPrompt', 'systemPromptHash')):
                    if (not isinstance(reviewer.get(text), str)
                            or sha(reviewer[text].encode('utf-8')) != reviewer.get(checksum)):
                        raise ValueError('Gallery reviewer prompt checksum differs')
                version = reviewer.get('rubricVersion', protocol.get('rubricVersion'))
                if not isinstance(version, str) or not version:
                    raise ValueError('Gallery reviewer rubric version is missing')
                result.append({field: reviewer[field] for field in (
                    'reviewerId', 'profile', 'systemPrompt', 'systemPromptHash', 'reviewPrompt', 'promptHash')} |
                    {'rubricVersion': version, 'assignmentCount': counts[key]})
            return {
                'protocolSha256': self.metadata['protocolSha256'],
                'rubricVersion': protocol.get('rubricVersion'),
                'evidenceInstruction': protocol.get('evidenceInstruction', ''),
                'referenceCatalog': catalog,
                'referenceCatalogSha256': protocol.get('referenceCatalogSha256'),
                'delivery': {
                    'caseSpecific': True,
                    'description': 'Each delivery contains the reviewer reviewPrompt followed by the frozen '
                                   'case evidence when present. Select a pair, order and dimension to inspect '
                                   'its exact delivered message.',
                },
                'outputSchema': json.dumps(protocol['outputSchema'], sort_keys=True, ensure_ascii=True),
                'reviewers': result,
            }

    def _reviewer_assignment(self, reviewer_id, pair_id):
        """Resolve actual side order; presentation numbers vary by dimension."""
        assignments, _ = self._room(pair_id, 0)
        with self._lock:
            if self._protocol is None:
                self._protocol = self._load_protocol()
            _, rows, reviewers = self._protocol
            if reviewer_id not in reviewers:
                raise KeyError('Unknown gallery reviewer')
            matches = [(order, profile) for (order, profile), key in assignments.items()
                       if rows[key]['reviewerId'] == reviewer_id]
            if len(matches) != 1:
                raise ValueError('Reviewer must have exactly one assignment for this pair')
            order, profile = matches[0]
            if reviewers[reviewer_id]['profile'] != profile:
                raise ValueError('Gallery reviewer allocation differs')
            return order, profile, rows[assignments[order, profile]]

    def reviewer_message(self, reviewer_id, pair_id):
        """Return the unchanged composer output for the allocated side order."""
        with self._lock:
            order, profile, _ = self._reviewer_assignment(reviewer_id, pair_id)
            return self.message(pair_id, order, profile)

    def reviewer_reference(self, reviewer_id, pair_id):
        """Return the size evidence in this reviewer's assigned side order."""
        with self._lock:
            _, profile, row = self._reviewer_assignment(reviewer_id, pair_id)
            if profile != 'proportions':
                return {'applicable': False}
            evidence = row.get('evidence')
            if evidence is None:
                return {'applicable': True, 'evidence': None}
            if digest(evidence) != row.get('evidenceSha256'):
                raise ValueError('Gallery case evidence checksum differs')
            # Read the frozen measurements so the tables and exact message agree.
            return {'applicable': True, 'evidenceSha256': row['evidenceSha256'], 'evidence': evidence}

    def fronts(self, pair_id, order):
        """Unblind one pair for the operator. Judge delivery never calls this method."""
        from serverless.cloud_benchmark.front_inspection import inspect_scene

        assignments, _ = self._room(pair_id, order)
        with self._lock:
            if self._protocol is None:
                self._protocol = self._load_protocol()
            protocol, rows, _ = self._protocol
            if self._source_scenes is None:
                scenes = json.loads(self._fetch('source/source-scenes.json'))['scenes']
                by_id = {scene['id']: scene for scene in scenes}
                if len(by_id) != len(scenes):
                    raise ValueError('Duplicate source scene identity')
                self._source_scenes = by_id
            row = rows[assignments[order, 'relationships']]
            sides = {}
            for side in ('left', 'right'):
                model = row[side + 'Condition']
                role = 'soilie' if model == 'soilie' else 'baseline'
                source = protocol['sceneProvenance'][row['pairId'] + ':' + role]
                url = row[side + 'Source']
                scene = self._source_scenes[source['sceneId']]
                if source['image'] != url or scene['model'] != model:
                    raise ValueError('Operator source and packet sides disagree')
                key = (source['sceneSha256'], url)
                if key not in self._front_reports:
                    if digest(scene) != source['sceneSha256']:
                        raise ValueError('Operator source scene differs from the frozen pair')
                    resource = protocol['sourceImages'][url]
                    svg = self._fetch(resource['file'])
                    if sha(svg) != resource['sha256']:
                        raise ValueError('Operator drawing differs from the sealed source')
                    self._front_reports[key] = inspect_scene(scene, svg)
                    if len(self._front_reports) > 32:
                        self._front_reports.popitem(last=False)
                self._front_reports.move_to_end(key)
                sides[side] = self._front_reports[key]
            return sides

    def side_labels(self):
        """Return the order-zero labels after checking both orders across all dimensions."""
        with self._lock:
            if self._protocol is None:
                self._protocol = self._load_protocol()
            protocol, rows, _ = self._protocol
            labels = {}
            for pair in self.pairs:
                assignments, _ = self._rooms[pair['id']]
                first = rows[assignments[0, 'relationships']]
                models = [first[s + 'Condition'] for s in ('left', 'right')]
                if set(models) != {'soilie', pair['baseline']}:
                    raise ValueError('Unexpected models for operator labels')
                for (order, _), key in assignments.items():
                    row = rows[key]
                    if [row[s + 'Condition'] for s in ('left', 'right')] != (models[::-1] if order else models):
                        raise ValueError('Operator labels disagree across dimensions')
                    for side in ('left', 'right'):
                        role = 'soilie' if row[side + 'Condition'] == 'soilie' else 'baseline'
                        if protocol['sceneProvenance'][row['pairId'] + ':' + role]['image'] != row[side + 'Source']:
                            raise ValueError('Misidentified source panel')
                labels[pair['id']] = models
            return labels

    def asset_preview(self, pair_id, order, side, number):
        """Only resolve an asset through the verified room and its numbered object."""
        from serverless.cloud_benchmark.front_soilie import asset_preview

        report = self.fronts(pair_id, order)[side]
        obj = next((o for o in report['objects'] if o['number'] == number), None)
        if not obj or report['model'] != 'soilie' or not obj.get('nativeAssetPreview'):
            raise KeyError('No native asset preview')
        scene = self._source_scenes[report['sceneId']]
        item = next(o for o in scene['objects'] if o['id'] == obj['sourceId'])
        image = asset_preview(item)
        if image is None:
            raise KeyError('Native asset unavailable')
        return image
