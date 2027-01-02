// Run via check_release_ui.py. No requests leave the browser.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const {pages, searchUrl, search} = JSON.parse(fs.readFileSync(0, 'utf8'));

(async () => {
    const browser = await chromium.launch({channel: 'msedge', headless: true});
    const failures = new Set();
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(3000);
        const root = path.resolve('static');
        page.on('pageerror', err => failures.add(page.url() + ' ' + err.message));
        await page.route('**/*', route => {
            const url = new URL(route.request().url());
            if (url.pathname === searchUrl && url.searchParams.get('q') === '1234') {
                return route.fulfill({json:search});
            }
            const file = path.resolve('.' + decodeURIComponent(url.pathname));
            if (url.hostname === 'localhost' && file.startsWith(root + path.sep)) {
                if (fs.existsSync(file)) return route.fulfill({path:file});
                failures.add('Missing ' + url.pathname);
            }
            const entry = Object.values(pages).find(([pathname]) => pathname === url.pathname + url.search);
            if (entry && route.request().resourceType() === 'document') {
                return route.fulfill({contentType:'text/html; charset=utf-8', body:entry[1]});
            }
            return route.abort();
        });
        for (const [width, height] of [[1366,768],[768,1024],[390,844]]) {
            await page.setViewportSize({width,height});
            for (const [name,[url]] of Object.entries(pages)) {
                await page.goto('http://localhost' + url);
                const problems = await page.evaluate(async () => {
                    await document.fonts.ready;
                    const errors = [];
                    const html = document.documentElement;
                    if (html.scrollWidth > html.clientWidth + 1) {
                        const offenders = [...document.querySelectorAll('body *')].filter(e =>
                            e.getBoundingClientRect().right > html.clientWidth + 1);
                        errors.push('overflow ' + html.scrollWidth + ' ' + offenders.slice(0,3).map(e => e.tagName + '.' + e.className));
                    }
                    if (!document.title.trim()) errors.push('empty title');
                    const ids = new Set();
                    for (const element of document.querySelectorAll('[id]')) {
                        if (element.id && ids.has(element.id)) errors.push('duplicate id ' + element.id);
                        ids.add(element.id);
                    }
                    for (const field of document.querySelectorAll('input,select,textarea')) {
                        if (field.checkVisibility({visibilityProperty:true}) && !field.labels?.length &&
                            !field.getAttribute('aria-label') && !field.getAttribute('aria-labelledby') &&
                            !field.title && !['submit','button'].includes(field.type)) {
                            errors.push('unlabelled ' + (field.id || field.name || field.outerHTML.slice(0,60)));
                        }
                    }
                    for (const b of document.querySelectorAll('button,a[href]')) {
                        if (b.offsetWidth && !b.textContent.trim() && !b.title && !b.getAttribute('aria-label')
                            && !b.querySelector('img[alt], .visually-hidden')) errors.push('unnamed ' + b.outerHTML.slice(0,95));
                    }
                    return errors;
                });
                problems.forEach(p => failures.add(name + ' ' + p));
                if (name === 'authapp:home') {
                    await page.locator('.dh-search-trigger').focus();
                    await page.keyboard.press('Control+k');
                    await page.waitForSelector('#dh-search[open]');
                    await page.locator('#dh-search input').fill('1234');
                    await page.waitForSelector('#ds-results .ds-current');
                    await page.keyboard.press('ArrowDown');
                    assert.match(await page.locator('.ds-selection').textContent(), /1234/);
                    await page.keyboard.press('Escape');
                    await page.waitForSelector('#dh-search', {state:'hidden'});
                    assert.ok(await page.locator('.dh-search-trigger').evaluate(el => el === document.activeElement));
                    if (width < 1200) {
                        await page.locator('.toggle-sidebar-btn').click();
                        await page.waitForSelector('.toggle-sidebar-btn[aria-expanded=true]');
                        await page.keyboard.press('Escape');
                        await page.waitForSelector('.toggle-sidebar-btn[aria-expanded=false]');
                    }
                }
            }
            console.log(width, Object.keys(pages).length, 'pages checked');
        }
        for (const problem of failures) console.error(problem);
        assert.equal(failures.size, 0);
    } finally {
        await browser.close();
    }
})().catch(err => {console.error(err); process.exitCode = 1;});
