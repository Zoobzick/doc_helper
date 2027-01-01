// Run: node --test scripts/test_batch_scans.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../static/assets/js/batch-scans.js'), 'utf8');

function setup({failFirst = false, cancel = false, failComplete = 0, failParts = 0} = {}) {
    function element() {
        return {
            events: {}, children: [],
            addEventListener(name, callback) { this.events[name] = callback; },
            classList: {add() {}, remove() {}, toggle() {}},
            querySelectorAll() { return []; },
            setAttribute() {},
            append(...children) { this.children.push(...children); },
            replaceChildren() { this.children = []; },
        };
    }
    const nodes = {'batch-scans': element()};
    for (const name of ['upload-form', 'status', 'progress', 'cancel', 'file', 'progress-wrap',
                        'dropzone', 'start', 'retry', 'queue', 'summary', 'clear']) {
        nodes['scan-' + name] = element();
    }
    nodes['batch-scans'].dataset = {startUrl: '/batches/1/scans/start/'};
    nodes['batch-scans'].querySelector = () => ({value: 'csrf'});
    const size = 1.5 * 1024 ** 3;
    const slices = [];
    nodes['scan-file'].files = [{name: 'scan.zip', size, slice(start, end) {
        const blob = {size: Math.min(end, size) - start}; slices.push(blob.size); return blob;
    }}];
    const calls = [];
    let reloads = 0, sends = 0;
    class XHR {
        constructor() { this.upload = {}; }
        open(method, url) { assert.equal(method, 'PUT'); assert.equal(url, 'https://s3.example/part'); }
        abort() { this.onabort(); }
        send(blob) {
            sends++;
            if (cancel) { nodes['scan-cancel'].events.click(); return; }
            if (sends <= failParts || (failFirst && sends === 1)) { this.onerror(); return; }
            this.upload.onprogress({loaded: blob.size});
            this.status = 200; this.onload();
        }
    }
    vm.runInNewContext(source, {
        DataTransfer: class { constructor() { this.files = []; this.items = {add: file => this.files.push(file)}; } },
        document: {createElement: element, getElementById: id => nodes[id]}, XMLHttpRequest: XHR,
        window: {addEventListener() {}, location: {reload() { reloads++; }}},
        setTimeout: callback => callback(),
        fetch: async (url, options) => {
            assert.equal(options.headers['X-CSRFToken'], 'csrf');
            calls.push(url);
            if (url.endsWith('/complete/') && failComplete-- > 0) throw Error('response lost');
            const payload = url.endsWith('/start/') ? {id: 'scan-uuid', part_size: 16 * 1024 ** 2}
                : url.endsWith('/part/') ? {url: 'https://s3.example/part'} : {ok: true};
            return {ok: true, json: async () => payload};
        },
    });
    const rows = nodes['scan-queue'].children;
    return {nodes, calls, slices, rows,
            drop: files => nodes['scan-dropzone'].events.drop({preventDefault() {}, dataTransfer: {files}}),
            retry: () => nodes['scan-retry'].events.click(),
            select: () => nodes['scan-file'].events.change(), get sends() { return sends; }, get reloads() { return reloads; },
            submit: () => nodes['scan-upload-form'].events.submit({preventDefault() {}})};
}

test('1.5 GiB file is sliced into 96 parts without reading the full file', async () => {
    const run = setup();
    run.select();
    await run.submit();
    assert.equal(run.sends, 96);
    assert.equal(run.slices.reduce((a, b) => a + b, 0), 1.5 * 1024 ** 3);
    assert.equal(run.calls.filter(url => url.endsWith('/complete/')).length, 1);
    assert.equal(run.reloads, 1);
});

test('a failed part is retried with a fresh signed URL', async () => {
    const run = setup({failFirst: true});
    run.select();
    await run.submit();
    assert.equal(run.sends, 97);
    assert.equal(run.calls.filter(url => url.endsWith('/part/')).length, 97);
    assert.equal(run.reloads, 1);
});

test('cancel aborts the request and cleans the multipart upload', async () => {
    const run = setup({cancel: true});
    run.select();
    await run.submit();
    assert.equal(run.sends, 1);
    assert.equal(run.calls.filter(url => url.endsWith('/delete/')).length, 1);
    assert.equal(run.calls.filter(url => url.endsWith('/complete/')).length, 0);
    assert.equal(run.reloads, 0);
    assert.equal(run.rows[0].children[2].textContent, 'Загрузка отменена.');
});

function file(name, size = 1024) {
    return {name, size, slice: () => ({size})};
}

test('drop is explicit and cannot replace files during upload', async () => {
    const run = setup();
    run.drop([file('Сканы.RAR')]);
    assert.match(run.rows[0].children[1].textContent, /Сканы.RAR/);
    assert.equal(run.calls.length, 0);
    const pending = run.submit();
    run.drop([file('other.zip')]);
    assert.equal(run.rows.length, 1);
    await pending;
    assert.equal(run.reloads, 1);
});

test('mixed selection skips invalid, empty, repeated and oversized files', async () => {
    const run = setup();
    run.drop([file('x.exe'), file('a.zip'), file('a.zip'), file('b.PDF'), file('big.rar', 6 * 1024 ** 3), file('empty.gz', 0)]);
    await run.submit();
    assert.equal(run.sends, 2);
    assert.equal(run.calls.filter(url => url.endsWith('/complete/')).length, 2);
    assert.equal(run.reloads, 0);
    assert.match(run.nodes['scan-summary'].textContent, /Сохранено 2 из 2/);
    assert.match(run.rows[2].children[2].textContent, /Уже в очереди/);
});

test('failed transfer is cleaned up and retry skips saved files', async () => {
    const run = setup({failParts: 3});
    run.drop([file('a.pdf'), file('b.zip')]);
    await run.submit();
    assert.equal(run.calls.filter(url => url.endsWith('/delete/')).length, 1);
    assert.equal(run.sends, 4);
    assert.equal(run.reloads, 0);
    await run.retry();
    assert.equal(run.sends, 5);
    assert.equal(run.reloads, 1);
});

test('lost completion response retries only completion', async () => {
    const run = setup({failComplete: 3});
    run.drop([file('a.pdf'), file('b.zip')]);
    await run.submit();
    assert.equal(run.reloads, 0);
    assert.equal(run.sends, 2);
    await run.retry();
    assert.equal(run.sends, 2);
    assert.equal(run.calls.filter(url => url.endsWith('/complete/')).length, 5);
    assert.equal(run.calls.filter(url => url.endsWith('/delete/')).length, 0);
    assert.equal(run.reloads, 1);
});

test('stop keeps the next item queued', async () => {
    const run = setup({cancel: true});
    run.drop([file('a.pdf'), file('b.zip')]);
    await run.submit();
    assert.equal(run.sends, 1);
    assert.equal(run.rows[1].children[2].textContent, 'В очереди');
});
