"""Responsive and interactive verification against a local, isolated preview.

The private credential JSON contains admin/client/staff login objects plus
product_id, product2_id (same category), completed_order_id, thread_id and slug.
The client must own the completed order and the support thread must be assigned
to the staff fixture. Never point this script at a production service.
"""
import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:8012')
    parser.add_argument('--output', default='.git/interface-verification')
    parser.add_argument('--executable')
    parser.add_argument('--flows-only', action='store_true', help='Reuse the page matrix from the same output directory and rerun interactions.')
    args = parser.parse_args()
    assert urlparse(args.base_url).hostname in {'127.0.0.1', 'localhost'}
    base = args.base_url.rstrip('/')
    cfg = json.loads(Path(args.credentials).read_text(encoding='utf-8'))
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    result = {'pages': [], 'flows': []}
    if args.flows_only:
        previous = json.loads((output / 'results.json').read_text(encoding='utf-8'))
        result['pages'] = previous['pages']

    def record(name, action):
        try:
            detail = action()
            result['flows'].append({'name': name, 'passed': True, 'detail': detail})
        except Exception as error:
            result['flows'].append({'name': name, 'passed': False, 'detail': str(error)[:1000]})

    def login(context, role):
        page = context.new_page()
        page.goto(base + '/login')
        page.locator('[name=identity]').fill(cfg[role]['username'])
        page.locator('[name=password]').fill(cfg[role]['password'])
        page.locator('button[type=submit]').click()
        page.wait_for_url('**/shop' if role == 'client' else '**/admin/dashboard' if role == 'admin' else '**/staff/dashboard')
        return page

    def post(page, path, **data):
        csrf = page.locator('meta[name=csrf-token]').get_attribute('content')
        return page.context.request.post(base + path, form={'csrf_token': csrf, **data},
                                         headers={'X-Requested-With': 'XMLHttpRequest'}, max_redirects=0)

    def save():
        (output / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **({'executable_path': args.executable} if args.executable else {}))
        for width, height in ([] if args.flows_only else [(1440, 1000), (768, 1024), (390, 844)]):
            for role in ['guest', 'client', 'staff', 'admin']:
                context = browser.new_context(viewport={'width': width, 'height': height})
                page = context.new_page() if role == 'guest' else login(context, role)
                if role == 'guest':
                    routes = ['/shop', f'/shop/product/{cfg["product_id"]}', '/cart', '/compare', '/blog', '/login', '/register']
                elif role == 'client':
                    post(page, f'/shop/cart/{cfg["product_id"]}', quantity='1')
                    post(page, f'/compare/{cfg["product_id"]}/add')
                    post(page, f'/compare/{cfg["product2_id"]}/add')
                    routes = ['/shop', f'/shop/product/{cfg["product_id"]}', '/cart', '/checkout', '/compare',
                              '/account/orders', f'/account/orders/{cfg["completed_order_id"]}', '/account/profile',
                              '/account/favorites', '/account/warranties', '/account/contributions', '/support',
                              '/support/new', f'/support/{cfg["thread_id"]}', '/blog/' + cfg['slug']]
                else:
                    routes = ['/admin/dashboard' if role == 'admin' else '/staff/dashboard',
                              '/business/products', '/business/sales', '/business/inventory', '/business/warranties',
                              '/business/low-stock', '/business/reports', '/business/content', '/business/content/new',
                              '/business/moderation', '/support', f'/support/{cfg["thread_id"]}']
                    if role == 'admin':
                        routes.append('/admin/staff')
                if role == 'guest':
                    routes.append('/forgot-password')
                else:
                    routes.append('/account/password')
                if role in ('admin', 'staff'):
                    routes.extend(['/business/returns', '/business/stock-counts', '/business/reports/stock',
                                   f'/business/products/{cfg["product_id"]}/details',
                                   f'/business/categories/{cfg["category_id"]}/attributes'])
                for index, route in enumerate(routes):
                    errors = []
                    def error_handler(error): errors.append(str(error))
                    def console_handler(message):
                        if message.type == 'error': errors.append(message.text)
                    page.on('pageerror', error_handler)
                    page.on('console', console_handler)
                    item = {'role': role, 'width': width, 'route': route}
                    try:
                        response = page.goto(base + route)
                        page.wait_for_load_state('networkidle')
                        item['http'] = response.status
                        item['overflow'] = page.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
                        item['broken_images'] = page.locator('img').evaluate_all('(els)=>els.filter(e=>e.complete&&e.naturalWidth===0).length')
                        if width in [1440, 390] and (role in ['guest', 'client'] or route in ['/business/reports', '/business/products']):
                            filename = f'{role}-{width}-{index}.png'
                            page.screenshot(path=str(output / filename))
                            item['screenshot'] = filename
                        item['passed'] = response.status == 200 and not item['overflow'] and not item['broken_images'] and not errors
                    except Exception as error:
                        item.update(passed=False, error=str(error)[:600])
                    item['errors'] = errors
                    result['pages'].append(item)
                    page.remove_listener('pageerror', error_handler)
                    page.remove_listener('console', console_handler)
                context.close()
                save()
                print(f'Checked {role}, {width}px', flush=True)

        client_context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        client = login(client_context, 'client')
        staff_context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        staff = login(staff_context, 'staff')
        pid, pid2, thread = cfg['product_id'], cfg['product2_id'], cfg['thread_id']

        def product_tabs():
            client.goto(base + f'/shop/product/{pid}')
            client.get_by_role('tab', name='Thông số kỹ thuật').click()
            expect(client.locator('#tab-specs')).to_be_visible()
            client.get_by_role('tab', name='Đánh giá', exact=True).click()
            expect(client.locator('.review-form')).to_be_visible()
        record('Product tabs and purchased-review eligibility', product_tabs)

        def favorites():
            button = client.locator(f'[data-favorite-id="{pid}"]').first
            client.wait_for_load_state('networkidle')
            previous = button.get_attribute('aria-pressed')
            with client.expect_response(lambda r: r.request.method == 'POST' and f'/favorites/{pid}' in r.url) as response:
                button.click()
            assert response.value.status == 200
            expect(button).to_have_attribute('aria-pressed', 'false' if previous == 'true' else 'true')
            client.reload()
            expect(client.locator(f'[data-favorite-id="{pid}"]').first).to_have_attribute('aria-pressed', 'false' if previous == 'true' else 'true')
        record('Favorite update persists after reload', favorites)

        def comparison():
            post(client, '/compare/clear')
            for identifier in [pid, pid2]:
                client.goto(base + f'/shop/product/{identifier}')
                with client.expect_response(lambda r: f'/compare/{identifier}/add' in r.url) as response:
                    client.locator(f'[data-compare-id="{identifier}"]').click()
                assert response.value.status == 200
            client.locator('[data-compare-go]').click()
            client.wait_for_url('**/compare')
            client.locator('[data-diff-toggle]').check()
            row = client.locator('tr').filter(has=client.locator('th', has_text='Model'))
            cells = row.locator('td').all_text_contents()
            if len(set(cells)) > 1:
                expect(row).to_be_visible()
            client.set_viewport_size({'width': 390, 'height': 844})
            assert not client.evaluate("(() => {const a=document.querySelector('.compare-bar__actions').getBoundingClientRect();return [...document.querySelectorAll('.compare-chip')].some(e=>{const r=e.getBoundingClientRect();return Math.min(a.right,r.right)>Math.max(a.left,r.left)&&Math.min(a.bottom,r.bottom)>Math.max(a.top,r.top)})})()")
            client.screenshot(path=str(output / 'comparison-mobile.png'))
            client.set_viewport_size({'width': 1440, 'height': 1000})
        record('Comparison and non-overlapping mobile tray', comparison)

        def cart_checkout():
            client.goto(base + f'/shop/product/{pid}')
            client.get_by_role('button', name='Thêm vào giỏ', exact=True).click()
            client.wait_for_url('**/shop')
            client.goto(base + '/cart')
            row = client.locator(f'[data-cart-row="{pid}"]')
            before = int(row.locator('[data-qty-input]').input_value())
            with client.expect_response(lambda r: f'/cart/item/{pid}' in r.url) as response:
                row.locator('[data-qty-inc]').click()
            assert response.value.status == 200
            expect(row.locator('[data-qty-input]')).to_have_value(str(before + 1))
            total = client.locator('[data-sum-total]').inner_text()
            assert not client.locator('[data-discount-form]').count()
            assert post(client, '/cart/discount', code='TECHFLOW10').status == 422
            client.screenshot(path=str(output / 'cart-desktop.png'))
            client.get_by_role('link', name='Tiến hành thanh toán', exact=True).click()
            expect(client.locator('.cart-summary__total')).to_contain_text(total)
            client.screenshot(path=str(output / 'checkout-desktop.png'))
            before_submit = client_context.storage_state()
            ticket = client.locator('[name=ticket]').input_value()
            token = client.locator('form:has([name=ticket]) [name=csrf_token]').input_value()
            client.get_by_role('button', name='Đặt hàng', exact=True).click()
            client.wait_for_url('**/account/orders')
            order_links = client.locator('table a[href^="/account/orders/"]')
            count = order_links.count()
            replay = pw.request.new_context(storage_state=before_submit)
            response = replay.post(base + '/checkout', form={'csrf_token': token, 'ticket': ticket}, max_redirects=0)
            assert response.status == 303
            replay.dispose()
            client.reload()
            assert order_links.count() == count, 'Retry created a second order'
            detail = client.locator('table a[href^="/account/orders/"]').first
            detail.click()
            expect(client.locator('h1')).to_contain_text('SO-')
            expect(client.locator('.order-history')).to_contain_text('Chờ xác nhận')
        record('Cart quantity, consistent total and actual checkout', cart_checkout)

        def support():
            client.goto(base + f'/support/{thread}')
            staff.goto(base + f'/support/{thread}')
            message = 'Browser verification ' + str(__import__('time').time_ns())
            staff.locator('#support-body').fill(message)
            with staff.expect_response(lambda r: r.request.method == 'POST' and r.url == base + f'/support/{thread}') as response:
                staff.locator('#support-reply-form button[type=submit]').click()
            assert response.value.status in [200, 303], f'Staff send returned {response.value.status}'
            expect(staff.locator('#support-body')).to_have_value('')
            expect(client.locator('.chat-bubble__body').filter(has_text=message)).to_be_visible(timeout=12000)
            client.locator('#support-body').fill('First verification message')
            with client.expect_response(lambda r: r.request.method == 'POST' and r.url == base + f'/support/{thread}') as first:
                client.locator('#support-reply-form button[type=submit]').click()
            assert first.value.status in [200, 303], f'Client send returned {first.value.status}'
            expect(client.locator('#support-body')).to_have_value('')
            client.locator('#support-body').fill('Rate limit verification')
            with client.expect_response(lambda r: r.request.method == 'POST' and r.url == base + f'/support/{thread}') as second:
                client.locator('#support-reply-form button[type=submit]').click()
            assert second.value.status == 429
            expect(client.locator('#support-feedback')).to_contain_text('10 giây')
            client.screenshot(path=str(output / 'support-feedback.png'))
        record('Staff chat, client polling and visible rate-limit feedback', support)

        def support_length():
            client.set_viewport_size({'width': 390, 'height': 844})
            client.goto(base + '/support/new')
            assert not client.locator('#compare-bar').count(), 'The comparison tray must not cover the support form'
            body = 'ộ' * 1990 + 'END-MARKER'
            client.locator('#subject').fill('Kiểm tra giữ nguyên nội dung <hỗ trợ>')
            client.locator('#category').select_option('Bảo hành')
            client.locator('#order').select_option(str(cfg['completed_order_id']))
            client.locator('#body').fill(body)
            with client.expect_response(lambda r: r.request.method == 'POST' and r.url == base + '/support/new') as response:
                client.get_by_role('button', name='Gửi yêu cầu', exact=True).click()
            assert response.value.status == 422
            expect(client.get_by_role('alert')).to_contain_text('Nội dung bạn nhập được giữ nguyên')
            expect(client.locator('#body')).to_have_value(body)
            expect(client.locator('#subject')).to_have_value('Kiểm tra giữ nguyên nội dung <hỗ trợ>')
            expect(client.locator('#category')).to_have_value('Bảo hành')
            expect(client.locator('#order')).to_have_value(str(cfg['completed_order_id']))
            assert not client.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
            client.screenshot(path=str(output / 'support-length-mobile.png'), full_page=True)
            maximum = 2000 - len('Danh mục: Bảo hành\n\n')
            corrected = body[-maximum:]
            client.locator('#body').fill(corrected)
            client.get_by_role('button', name='Gửi yêu cầu', exact=True).click()
            client.wait_for_url(lambda url: urlparse(url).path.removeprefix('/support/').isdigit())
            expect(client.locator('.chat-bubble__body')).to_have_text('Danh mục: Bảo hành\n\n' + corrected)
            client.set_viewport_size({'width': 1440, 'height': 1000})
        record('Support length feedback preserves form and saves full text', support_length)

        def mobile_navigation():
            client.set_viewport_size({'width': 390, 'height': 844})
            client.goto(base + '/shop')
            toggle = client.locator('[data-nav-toggle]')
            toggle.click()
            expect(client.locator('#store-nav')).to_be_visible()
            client.keyboard.press('Escape')
            expect(client.locator('#store-nav')).to_be_hidden()
            expect(toggle).to_be_focused()
            client.locator('#accountMenu').click()
            expect(client.locator('.store-account-menu')).to_be_visible()
            for width in [320, 360]:
                client.set_viewport_size({'width': width, 'height': 844})
                client.goto(base + '/shop')
                assert not client.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
        record('Mobile menus, Escape focus and narrow screens', mobile_navigation)
        client_context.close()
        staff_context.close()
        browser.close()

    save()
    bad_pages = sum(not page['passed'] for page in result['pages'])
    bad_flows = sum(not flow['passed'] for flow in result['flows'])
    print(f'Pages: {len(result["pages"])}; failing pages: {bad_pages}; flows: {len(result["flows"])}; failing flows: {bad_flows}')
    if bad_pages or bad_flows:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
