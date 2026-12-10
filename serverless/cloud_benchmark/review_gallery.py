"""Browse exact blinded review packets from private R2 in a local browser."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
from urllib.parse import unquote, urlsplit
import webbrowser

from serverless.cloud_benchmark.watch_review import PROFILE_LABELS


class GalleryServer(ThreadingHTTPServer):
    def __init__(self, gallery):
        self.gallery = gallery
        self.page = Path(__file__).with_name('review_gallery.html').read_bytes()
        self.base = '/' + secrets.token_urlsafe(24) + '/'
        self.catalog = json.dumps({
            'pairs': gallery.pairs,
            'profiles': [{'id': key, 'label': label} for key, label in PROFILE_LABELS.items()],
        }).encode()
        super().__init__(('127.0.0.1', 0), GalleryHandler)
        self.authority = f'127.0.0.1:{self.server_port}'
        self.url = 'http://' + self.authority + self.base


class GalleryHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Request paths include the private local session URL and individual case.
        pass

    def reply(self, status, body=b'', kind='text/plain; charset=utf-8'):
        try:
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; "
                             "form-action 'none'; base-uri 'none'")
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Rapid scrolling or closing the tab can cancel a successful read.
            pass

    def route(self):
        path = urlsplit(self.path).path
        if self.headers.get('Host') != self.server.authority or not path.startswith(self.server.base):
            return None
        return path[len(self.server.base):]

    def do_GET(self):
        route = self.route()
        if route == '':
            self.reply(200, self.server.page, 'text/html; charset=utf-8')
            return
        if route == 'api/pairs':
            self.reply(200, self.server.catalog, 'application/json; charset=utf-8')
            return
        if route == 'api/reviewer-prompts':
            try:
                self.reply(200, json.dumps(self.server.gallery.reviewer_prompts(), allow_nan=False).encode(),
                           'application/json; charset=utf-8')
            except (ValueError, KeyError, OSError, RuntimeError):
                self.reply(502, b'Could not verify the frozen reviewer prompts.')
            return
        if route == 'api/sides':
            try:
                self.reply(200, json.dumps(self.server.gallery.side_labels()).encode(),
                           'application/json; charset=utf-8')
            except (ValueError, KeyError, OSError, RuntimeError):
                self.reply(502, b'Could not verify the generator on each side.')
            return
        parts = route.split('/') if route else []
        if len(parts) == 4 and parts[0] == 'api' and parts[1] in ('reviewer-message', 'reviewer-reference'):
            try:
                reviewer, pair = unquote(parts[2]), unquote(parts[3])
                if parts[1] == 'reviewer-reference':
                    self.reply(200, json.dumps(self.server.gallery.reviewer_reference(reviewer, pair),
                                               allow_nan=False).encode(), 'application/json; charset=utf-8')
                else:
                    self.reply(200, self.server.gallery.reviewer_message(reviewer, pair).encode())
            except KeyError:
                self.reply(404, b'Unknown reviewer or review pair.')
            except (ValueError, OSError, RuntimeError):
                self.reply(502, b'Could not verify the reviewer message.')
            return
        if (len(parts) not in (4, 5, 6) or parts[0] != 'api' or parts[3] not in ('0', '1')
                or not ((parts[1] in ('image', 'fronts') and len(parts) == 4) or
                        (parts[1] == 'asset' and len(parts) == 6 and parts[4] in ('left', 'right')
                         and parts[5] in tuple('123456789')) or
                        (parts[1] == 'message' and len(parts) == 5 and parts[4] in PROFILE_LABELS))):
            self.reply(404)
            return
        pair, order = unquote(parts[2]), int(parts[3])
        try:
            if parts[1] == 'image':
                self.reply(200, self.server.gallery.image(pair, order), 'image/png')
            elif parts[1] == 'fronts':
                self.reply(200, json.dumps(self.server.gallery.fronts(pair, order), allow_nan=False).encode(),
                           'application/json; charset=utf-8')
            elif parts[1] == 'asset':
                self.reply(200, self.server.gallery.asset_preview(pair, order, parts[4], parts[5]), 'image/png')
            else:
                self.reply(200, self.server.gallery.message(pair, order, parts[4]).encode())
        except KeyError:
            self.reply(404, b'Unknown review pair.')
        except Exception as error:
            print(f'Review packet read failed ({type(error).__name__}).', file=sys.stderr, flush=True)
            self.reply(502, b'The frozen packet could not be retrieved and verified.')

    def do_POST(self):
        if self.route() != 'api/close' or self.headers.get('Origin') != 'http://' + self.server.authority:
            self.reply(404)
            return
        self.reply(200, b'Viewer closed.')
        self.server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receipt', required=True, type=Path, help='Final private review preparation receipt')
    parser.add_argument('--credentials', type=Path, help='Private R2 credential file (or set SOILIE_R2_CREDENTIAL_FILE)')
    parser.add_argument('--no-open', action='store_true', help='Print the local URL without opening a browser')
    args = parser.parse_args()
    from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client
    from serverless.cloud_benchmark.review_gallery_data import Gallery
    from serverless.cloud_benchmark.review_r2 import Vault

    if args.credentials:
        os.environ['SOILIE_R2_CREDENTIAL_FILE'] = str(args.credentials.resolve())
    os.environ['SOILIE_R2_ENDPOINT'] = ENDPOINT
    try:
        receipt = json.loads(args.receipt.read_bytes())
        vault = Vault(r2_client().client, receipt['protocolSha256'], receipt['owner'])
        gallery = Gallery(vault, receipt)
        with GalleryServer(gallery) as server:
            print(f'Open {server.url}', flush=True)
            print('Use Close viewer in the browser or Ctrl+C here to exit.', flush=True)
            if not args.no_open:
                webbrowser.open_new_tab(server.url)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f'Unable to open the review gallery ({type(error).__name__}). Check the receipt and '
              'private R2 access.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
