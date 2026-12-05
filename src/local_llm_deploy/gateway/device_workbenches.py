"""Explicit device routes owned by the gateway; no project discovery or storage."""
from urllib.parse import urlsplit

from .routing import RoutingError, normalize_proxy_path

INDEX = '/api/v1/device-workbenches'
PREFIX = '/workbenches/'


def dispatch(handler, writer, app):
    auth = app.raw.get('auth') or {}
    if auth.get('upstream') != 'bearer-file':
        return False
    path = normalize_proxy_path(handler.path)
    parsed = urlsplit(path)
    remainder = parsed.path[len(app.prefix):]
    if remainder != INDEX and not remainder.startswith(PREFIX):
        return False
    ctx = handler.context
    if not ctx.mounted_auth.credentials(handler, app, workbench=True)[-1]:
        raise RoutingError(401, '请先从设备网关页面登录，再打开工作台')
    mappings = app.raw.get('device_workbenches', {})
    if remainder == INDEX:
        if handler.command not in ('GET', 'HEAD'):
            raise RoutingError(405, 'Method not allowed')
        handler._json(writer, {'data': {'devices': {key: './workbenches/' + key + '/' for key in mappings}}})
        return True
    device_id, separator, suffix = remainder[len(PREFIX):].partition('/')
    upstream = mappings.get(device_id)
    if not upstream:
        raise RoutingError(404, '此设备尚未配置代理入口')
    if not separator:
        if handler.command not in ('GET', 'HEAD'):
            raise RoutingError(400, '工作台入口需要尾部斜线')
        writer.start(308, {'Location': './' + device_id + '/' + ('?' + parsed.query if parsed.query else '')})
        writer.finish()
        return True
    target = upstream.rstrip('/') + '/' + suffix + ('?' + parsed.query if parsed.query else '')
    # Validate the external origin first, then strip all gateway credentials.
    headers = {k: v for k, v in handler.headers.items()
               if k.lower() not in ('authorization', 'cookie', 'origin', 'referer', 'forwarded', 'x-real-ip')
               and not k.lower().startswith(('x-gateway-', 'x-forwarded-'))}
    origin = urlsplit(upstream)
    headers['Origin'] = f'{origin.scheme}://{origin.netloc}'
    ctx.transport.forward(handler, writer, target, handler.command, handler._body(), headers,
                          timeout=app.timeout if app.timeout is not None else ctx.settings.api_timeout)
    return True
