// Local UI smoke test: no credentials, remote storage, or reviewer calls.
// Run: node serverless/tests/review-gallery.browser.mjs <Playwright dependency root>
import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const dependencyRoot = resolve(process.argv[2] || '.');
const { chromium } = createRequire(join(dependencyRoot, 'package.json'))('playwright');
const html = await readFile(new URL('../cloud_benchmark/review_gallery.html', import.meta.url));
const profiles = ['proportions', 'orientation', 'access', 'relationships', 'room_function'];
const pairs = [
  { id: 'set-a:first', baseline: 'layoutgpt', roomType: 'bedroom' },
  { id: 'set-a:second', baseline: 'layoutgpt', roomType: 'bedroom' },
  { id: 'set-b:third', baseline: 'infinigen_controlled', roomType: 'living_room' },
];
const reviewers = profiles.flatMap(profile => [1, 2].map(number => ({
  reviewerId: `${profile}-reviewer-${number}`, profile, rubricVersion: 'functional-v6',
  systemPrompt: `System instructions for ${profile}, reviewer ${number}.\nPreserve exact text: <front> & foot.`,
  systemPromptHash: `system-${profile}-${number}`,
  reviewPrompt: `Review ${profile}.\nReviewer ${number} must use the green arrowhead direction.`,
  promptHash: `prompt-${profile}-${number}`, assignmentCount: pairs.length,
})));
const completeMessage = (reviewer, pair) => `Complete message for ${reviewer}\nPair: ${pair}\nExact punctuation: <front> & foot.\n`;
const catalog = { version: 'frozen-catalog', scope: 'Illustrative only, not size limits.', products: [
  { id: 'sample-table', category: 'table', dimensionsIn: [20, 30, 40], source: 'https://example.invalid/source' },
] };
const caseEvidence = (reviewer, pair, order) => {
  const objects = [
    { id: '1', category: 'table', volume: 0.24, dimensions: { horizontalLong: 1.2, horizontalShort: .4, height: .5 } },
    { id: '2', category: 'chair', volume: 0.16, dimensions: { horizontalLong: .5, horizontalShort: .4, height: .8 } },
  ];
  const [first, second] = order ? [...objects].reverse() : objects;
  const side = object => ({ objects: [{ id: object.id, category: object.category }],
    boxVolumesM3: { [object.id]: object.volume }, boxDimensionsM: { [object.id]: object.dimensions }, volumeRatios: [] });
  const evidence = { order, left: side(first), right: side(second), fixtureIdentity: `${reviewer}/${pair}/${order}` };
  if (!order) evidence.left.volumeRatios = [{ objects: ['1', '2'], ratio: 1.5 }];
  return evidence;
};
let historicalCatalog = false;
// Pixel content is immaterial here; the browser still loads and decodes an image.
const pixel = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j2ioAAAAASUVORK5CYII=', 'base64');
const requests = [];
const server = createServer((request, response) => {
  const path = new URL(request.url, 'http://localhost').pathname;
  requests.push(path);
  response.setHeader('Cache-Control', 'no-store');
  const json = value => { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify(value)); };
  if (path === '/') { response.setHeader('Content-Type', 'text/html'); response.end(html); }
  else if (path === '/api/pairs') json({ pairs, profiles: profiles.map(id => ({ id, label: id === 'proportions' ? 'Size' : id.replaceAll('_', ' ') })) });
  else if (path === '/api/sides') json(Object.fromEntries(pairs.map(pair => [pair.id, ['soilie', pair.baseline]])));
  else if (path === '/api/reviewer-prompts') json({ reviewers, referenceCatalog: historicalCatalog ? catalog : null,
    evidenceInstruction: 'Read only the supplied pair.', outputSchema: '{"winner":"left|right|tie"}' });
  else if (path.startsWith('/api/reviewer-reference/')) {
    const [, , , reviewer, pair] = path.split('/');
    const reviewerId = decodeURIComponent(reviewer);
    const order = reviewerId.endsWith('-2') ? 1 : 0;
    json({ order, evidence: caseEvidence(reviewerId, decodeURIComponent(pair), order) });
  }
  else if (path.startsWith('/api/reviewer-message/')) {
    const [, , , reviewer, pair] = path.split('/');
    response.setHeader('Content-Type', 'text/plain; charset=utf-8');
    response.end(completeMessage(decodeURIComponent(reviewer), decodeURIComponent(pair)));
  } else if (path.startsWith('/api/image/')) { response.setHeader('Content-Type', 'image/png'); response.end(pixel); }
  else { response.statusCode = 404; response.end(); }
});

// Playwright creates its browser profile using the process temp directory.
const scratchRoot = fileURLToPath(new URL('../../.codex/', import.meta.url));
await mkdir(scratchRoot, { recursive: true });
const scratch = await mkdtemp(join(scratchRoot, 'review-gallery-test-'));
Object.assign(process.env, { TMPDIR: scratch, TEMP: scratch, TMP: scratch });
let browser;
const errors = [];
try {
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  const url = `http://127.0.0.1:${server.address().port}/`;
  browser = await chromium.launch({ headless: true, executablePath: process.env.REVIEW_CHROMIUM });
  for (const width of [1440, 768]) {
    const page = await browser.newPage({ viewport: { width, height: 1024 } });
    page.on('pageerror', error => errors.push(error.message));
    const textEquals = async (id, text) => {
      await page.waitForFunction(({ id, text }) => document.getElementById(id)?.textContent === text, { id, text });
    };
    await page.goto(url);
    await page.locator('#rail .pair').first().waitFor();
    await page.locator('#room').selectOption('bedroom');
    await page.locator('#baseline').selectOption('layoutgpt');
    await page.getByRole('button', { name: 'Next pair', exact: true }).click();
    await page.locator('#swap').click();
    await page.waitForFunction(() => new URLSearchParams(location.hash.slice(1)).get('pair') === 'set-a:second');
    const preservedHash = new URL(page.url()).hash;
    const pairState = () => {
      const hash = new URLSearchParams(new URL(page.url()).hash.slice(1));
      return ['pair', 'order', 'room', 'baseline'].map(key => [key, hash.get(key)]);
    };
    const preservedState = pairState();
    await page.getByRole('tab', { name: 'Reviewer prompts', exact: true }).click();
    assert.equal(await page.locator('#prompts-tab').getAttribute('aria-selected'), 'true');
    await page.locator('#prompt-reviewer option').nth(9).waitFor({ state: 'attached' });
    assert.equal(await page.locator('#prompt-reviewer option').count(), 10);
    assert.deepEqual(await page.evaluate(() => {
      const selectors = ['#prompt-system', '#prompt-instructions', '#prompt-evidence', '#prompt-size-tables', '#prompt-reference',
        '#prompt-schema', '#prompt-delivery', '#prompt-attachment'];
      return selectors.map(selector => document.querySelector(selector)).sort((a, b) =>
        a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1).map(node => '#' + node.id);
    }), ['#prompt-system', '#prompt-instructions', '#prompt-evidence', '#prompt-size-tables', '#prompt-reference', '#prompt-schema', '#prompt-delivery', '#prompt-attachment'],
    'Prompt content must follow the requested reviewer reading order');
    await page.locator('#prompt-pair').selectOption('set-b:third');
    await page.waitForFunction(() => document.querySelector('#prompt-reference')?.textContent.includes('fixtureIdentity'));
    assert.equal(await page.locator('#prompt-attachment').evaluate(node => node.open), false);
    assert.equal(await page.locator('#prompt-attachment-image').getAttribute('src'), null,
      'The paired image must remain unloaded while its disclosure is closed');
    // Every profile's two reviewers must display their own exact saved strings.
    for (const reviewer of reviewers) {
      await page.locator('#prompt-reviewer').selectOption(reviewer.reviewerId);
      await textEquals('prompt-system', reviewer.systemPrompt);
      await textEquals('prompt-instructions', reviewer.reviewPrompt);
      const expectedOrder = reviewer.reviewerId.endsWith('-2') ? 1 : 0;
      await textEquals('prompt-reference', JSON.stringify(caseEvidence(reviewer.reviewerId, 'set-b:third', expectedOrder), null, 2));
      assert.equal(await page.locator('#prompt-size').isVisible(), reviewer.profile === 'proportions');
      assert.equal(await page.locator('#prompt-catalog').isVisible(), false);
    }
    for (const reviewer of reviewers.filter(row => row.profile === 'proportions')) {
      await page.locator('#prompt-reviewer').selectOption(reviewer.reviewerId);
      await page.locator('#prompt-pair').selectOption('set-b:third');
      const expectedOrder = reviewer.reviewerId.endsWith('-2') ? 1 : 0;
      await textEquals('prompt-reference', JSON.stringify(caseEvidence(reviewer.reviewerId, 'set-b:third', expectedOrder), null, 2));
      const leftRow = expectedOrder ? '2\tchair\t0.5\t0.4\t0.8\t0.16' : '1\ttable\t1.2\t0.4\t0.5\t0.24';
      const rightRow = expectedOrder ? '1\ttable\t1.2\t0.4\t0.5\t0.24' : '2\tchair\t0.5\t0.4\t0.8\t0.16';
      assert.equal(await page.getByRole('table', { name: 'left metric box sizes' }).innerText(), `Object\tCategory\tLong span (m)\tShort span (m)\tPosed height (m)\tBox volume (m³)\n${leftRow}`);
      assert.equal(await page.getByRole('table', { name: 'left observed volume ratios' }).innerText(), expectedOrder
        ? 'First / second object\tRatio' : 'First / second object\tRatio\n1 / 2\t1.5');
      assert.equal(await page.getByRole('table', { name: 'right metric box sizes' }).innerText(), `Object\tCategory\tLong span (m)\tShort span (m)\tPosed height (m)\tBox volume (m³)\n${rightRow}`);
      assert.equal(await page.locator('#prompt-size-heading').textContent(), 'Size evidence');
      assert.match(await page.locator('#prompt-reviewer option:checked').textContent(), /Size/);
      assert.equal(await page.locator('#prompts-view select').count(), 2, 'Reviewer and one shared pair selector expected');
    }
    assert.equal(await page.locator('#prompt-size').innerText().then(text => /catalog|normaliz|smallest/i.test(text)), false);
    assert.deepEqual(pairState(), preservedState, 'Catalog pair selection changed the viewed pair');
    for (const reviewer of reviewers.slice(0, 2)) {
      await page.locator('#prompt-reviewer').selectOption(reviewer.reviewerId);
      const order = reviewer.reviewerId.endsWith('-2') ? 1 : 0;
      await page.locator('#prompt-attachment > summary').click();
      await page.waitForFunction(() => document.querySelector('#prompt-attachment-image')?.naturalWidth > 0);
      assert.equal(new URL(await page.locator('#prompt-attachment-image').getAttribute('src'), url).pathname,
        `/api/image/set-b%3Athird/${order}`);
      await page.locator('#prompt-attachment > summary').click();
      await page.waitForFunction(() => !document.querySelector('#prompt-attachment-image')?.hasAttribute('src'));
      assert.equal(await page.locator('#prompt-attachment-image').getAttribute('src'), null,
        'Closing the image disclosure must release its image');
    }
    const beforeMessage = requests.filter(path => path.startsWith('/api/reviewer-message/')).length;
    await page.locator('#prompt-reviewer').selectOption(reviewers.at(-1).reviewerId);
    assert.equal(await page.locator('#prompt-delivery').evaluate(node => node.open), false);
    assert.equal(requests.filter(path => path.startsWith('/api/reviewer-message/')).length, beforeMessage,
      'Exact raw text should remain unopened and lazy');
    await page.locator('#prompt-delivery > summary').click();
    const reviewer = reviewers.at(-1).reviewerId;
    await page.locator('#prompt-pair').selectOption('set-b:third');
    await textEquals('prompt-message', completeMessage(reviewer, 'set-b:third'));
    assert.deepEqual(pairState(), preservedState, 'Prompt pair selection changed the viewed pair');
    await page.locator('#prompt-pair').focus();
    await page.keyboard.press('ArrowRight');
    assert.deepEqual(pairState(), preservedState, 'Prompt keyboard input navigated the packet rail');
    await page.locator('#prompts-tab').focus();
    await page.keyboard.press('ArrowLeft');
    assert.equal(await page.locator('#pairs-tab').getAttribute('aria-selected'), 'true');
    assert.equal(await page.locator('#pairs-tab').evaluate(node => node === document.activeElement), true);
    assert.equal(new URL(page.url()).hash, preservedHash);
    assert.equal(await page.locator('#room').inputValue(), 'bedroom');
    assert.equal(await page.locator('#baseline').inputValue(), 'layoutgpt');
    assert.equal(await page.locator('#swap').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#jump').inputValue(), '2');
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.locator('#prompts-tab').getAttribute('aria-selected'), 'true');
    assert.deepEqual(pairState(), preservedState);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `Horizontal overflow at ${width}px`);
    await page.close();
    console.log(`Reviewer prompts UI passed at ${width}px: ordered prompt evidence for all profiles, both reviewer image orders, lazy disclosures, exact message and keyboard state.`);
  }
  historicalCatalog = true;
  const historical = await browser.newPage();
  await historical.goto(server.address() && `http://127.0.0.1:${server.address().port}/#tab=prompts`);
  await historical.locator('#prompt-reviewer').selectOption(reviewers[0].reviewerId);
  await historical.locator('#prompt-catalog details > summary').click();
  assert.equal(await historical.locator('#prompt-catalog-full').textContent(), JSON.stringify(catalog, null, 2));
  await historical.close();
  assert.deepEqual(errors, [], 'Uncaught browser errors');
  assert.ok(requests.some(path => path.startsWith('/api/reviewer-message/')), 'Complete-message API was never used');
} finally {
  await browser?.close();
  server.closeAllConnections();
  await new Promise(resolve => server.close(resolve));
  await rm(scratch, { recursive: true, force: true });
}
