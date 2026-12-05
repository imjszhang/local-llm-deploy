"""PKM discovery registry, isolated from video business records and credentials.

Shares the authenticated immutable-delivery transport contract, while its own
metadata fields distinguish content types and preserve human-facing aliases.
"""
import copy
import json
from .routing import RoutingError
from .js_video_devices import JsVideoStore, _text, _object


def _publications(value):
    if not isinstance(value, list) or len(value) > 1000:
        raise RoutingError(400, '发布证据无效')
    result = []
    for item in value:
        _object(item)
        entry = {key: copy.deepcopy(item[key]) for key in ('platform', 'url', 'record', 'version', 'revisionId',
                 'legacy', 'basis', 'history', 'publishedAt', 'legacyVersionUnknown', 'reference', 'referenceHash') if key in item}
        if len(json.dumps(entry, ensure_ascii=False)) > 20000:
            raise RoutingError(400, '发布证据过长')
        result.append(entry)
    return result


class PkmStore(JsVideoStore):
    metadata_fields = ('contentId', 'contentType', 'versionLabel', 'incompleteFiles')
    allow_unknown_origin = True
    normalize_publications = staticmethod(_publications)
    file_metadata_fields = ('relativePath',)

    def heartbeat(self, input, token, now=None):
        _object(input)
        for item in input.get('deliveries', []) if isinstance(input.get('deliveries'), list) else []:
            _object(item)
            for field in self.metadata_fields[:3]:
                _text(item.get(field), field, 200)
            missing = item.get('incompleteFiles', 0)
            if isinstance(missing, bool) or not isinstance(missing, int) or not 0 <= missing <= 100000:
                raise RoutingError(400, '缺失文件数量无效')
        return super().heartbeat(input, token, now)
