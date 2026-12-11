"""Exercise multipart upload limits through a LOCAL test Nginx, never production.

Creates one draft post/image in the isolated preview. Requires requirements-ui.txt,
Pillow, an admin fixture JSON (same format as verify_interface_ui.py), and a
writable local uploads volume. No fixture credentials are printed or exported.
"""
import argparse
import io
import json
import random
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image
from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:8001')
    parser.add_argument('--output', default='.git/upload-proxy-results.json')
    args = parser.parse_args()
    assert urlparse(args.base_url).hostname in {'127.0.0.1', 'localhost'}
    cfg = json.loads(Path(args.credentials).read_text(encoding='utf-8'))
    results = []

    def png(size):
        buffer = io.BytesIO()
        Image.frombytes('RGB', (size, size), random.Random(size).randbytes(size * size * 3)).save(buffer, format='PNG')
        return buffer.getvalue()

    with sync_playwright() as pw:
        context = pw.request.new_context(base_url=args.base_url.rstrip('/'))
        login = context.get('/login')
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', login.text()).group(1)
        assert context.post('/login', form={'identity': cfg['admin']['username'],
            'password': cfg['admin']['password'], 'csrf_token': token}, max_redirects=0).status == 302
        page = context.get('/business/content/new')
        assert page.status == 200
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text()).group(1)
        for name, size, expected in [('valid-over-1mib', 800, 303), ('image-over-6mib', 1450, 422),
                                     ('request-over-8mib', 1700, 413)]:
            raw = png(size)
            slug = 'upload-probe-' + secrets.token_hex(8)
            response = context.post('/business/content/new', multipart={
                'csrf_token': token, 'title': slug, 'slug': slug, 'body': 'Isolated upload limit probe',
                'status': 'draft', 'cover': {'name': 'probe.png', 'mimeType': 'image/png', 'buffer': raw}},
                max_redirects=0)
            assert response.status == expected, f'{name}: HTTP {response.status}, expected {expected}'
            if expected == 303:
                listing = context.get('/business/content')
                assert slug in listing.text()
                rows = re.findall(r'<tr\b[^>]*>.*?</tr>', listing.text(), flags=re.S)
                row = next(row for row in rows if slug in row)
                path = re.search(r'href="([^"]+/edit)"', row).group(1)
                saved = context.get(path)
                image_url = re.search(r'<img class="img-thumbnail feature-cover" src="([^"]+)"', saved.text()).group(1)
                image = context.get(image_url)
                assert image.status == 200 and image.headers['content-type'].startswith('image/webp')
                with Image.open(io.BytesIO(image.body())) as decoded:
                    assert decoded.size == (800, 800)
            elif expected == 422:
                assert '6 MB' in response.text()
                assert slug not in context.get('/business/content').text()
            results.append({'case': name, 'png_bytes': len(raw), 'status': response.status, 'passed': True})
        context.dispose()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps(results))


if __name__ == '__main__':
    main()
