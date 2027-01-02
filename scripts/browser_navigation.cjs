/* Run dashboard scripts and inspect the URL produced by every navigation click. */
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');

let playwright;
try {
  playwright = require('playwright');
} catch {
  playwright = require(path.join(os.homedir(),
    '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
}

const configuration = JSON.parse(fs.readFileSync(0, 'utf8'));
const base = new URL(configuration.baseUrl);
const navigation = 'nav[aria-label="Dashboard pages"]';
const dateFormatter = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit',
});

function centralDay() {
  const parts = Object.fromEntries(dateFormatter.formatToParts(
    configuration.now ? new Date(configuration.now) : new Date()
  ).map(part => [part.type, part.value]));
  return parts.year + parts.month + parts.day;
}

function validateUrl(value, expected, source) {
  const url = new URL(value, base);
  const target = new URL(expected, base);
  for (const tag of url.searchParams.getAll('release')) {
    const date = tag.slice(0, 8);
    const stamp = new Date(date.slice(0, 4) + '-' + date.slice(4, 6) + '-' + date.slice(6, 8) + 'T12:00:00Z');
    const validDate = Number.isFinite(stamp.getTime()) &&
      stamp.toISOString().slice(0, 10).replaceAll('-', '') === date;
    const reason = configuration.releaseReasons[tag];
    if (!/^[0-9]{8}(?:-[A-Za-z0-9][A-Za-z0-9._-]*)?$/.test(tag) || !validDate ||
        date !== centralDay() || typeof reason !== 'string' || !reason.trim()) {
      throw new Error(source + ' produced an invalid, expired, or undocumented navigation release tag ' + JSON.stringify(tag));
    }
  }
  url.searchParams.delete('release');
  target.searchParams.delete('release');
  // The initial verification query belongs only to the source page.
  if (url.href !== target.href) {
    throw new Error(source + ' navigated to ' + value + '; expected ' + expected);
  }
  return new URL(value, base).href;
}

async function settled(page) {
  await page.waitForLoadState('load');
  await page.waitForTimeout(200);
}

async function verify() {
  const browser = await playwright.chromium.launch({headless: true});
  try {
    const context = await browser.newContext({
      serviceWorkers: 'block',
      extraHTTPHeaders: {'Cache-Control': 'no-cache'},
    });
    const errors = [];
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.on('pageerror', error => errors.push(error.message));
    if (configuration.assets) {
      await context.route('**/*', route => {
        const url = new URL(route.request().url());
        const relative = decodeURIComponent(url.pathname.slice(base.pathname.length));
        const content = url.origin === base.origin && url.pathname.startsWith(base.pathname)
          ? configuration.assets[relative] : undefined;
        if (content === undefined) return route.abort();
        const types = {'.html':'text/html', '.js':'text/javascript', '.css':'text/css',
          '.json':'application/json', '.csv':'text/csv'};
        return route.fulfill({
          status: 200,
          contentType: types[path.extname(relative)] || 'application/octet-stream',
          body: Buffer.from(content, 'base64'),
        });
      });
    }
    page.on('response', response => {
      if (response.request().isNavigationRequest() && response.frame() === page.mainFrame() && !response.ok()) {
        errors.push('Navigation HTTP ' + response.status() + ': ' + response.url());
      }
    });
    const clicks = [];
    for (const [source, links] of Object.entries(configuration.menus)) {
      for (let index = 0; index < links.length; index += 1) {
        errors.length = 0;
        const sourceUrl = new URL(source, base);
        sourceUrl.searchParams.set('verify', 'navigation-' + Date.now() + '-' + index);
        const response = await page.goto(sourceUrl.href, {waitUntil: 'load'});
        if (!response || !response.ok()) throw new Error('Navigation source failed to load: ' + source);
        await settled(page);
        const menu = page.locator(navigation);
        if (await menu.count() !== 1 || !await menu.isVisible()) {
          throw new Error(source + ' has no single visible dashboard navigation');
        }
        const anchors = menu.locator('a');
        if (await anchors.count() !== links.length) {
          throw new Error(source + ' changed the dashboard navigation links with JavaScript');
        }
        const link = anchors.nth(index);
        if (!await link.isVisible()) throw new Error(source + ' has a hidden navigation link');
        const expected = new URL(links[index], new URL(source, base)).href;
        const href = await link.getAttribute('href');
        if (href === null) throw new Error(source + ' has a navigation link without an href');
        validateUrl(new URL(href, sourceUrl).href, expected, source);
        await link.click();
        await settled(page);
        const finalUrl = validateUrl(page.url(), expected, source);
        if (errors.length) throw new Error(source + ' raised a JavaScript error: ' + errors[0]);
        if (!await page.locator(navigation).isVisible()) {
          throw new Error('Navigation destination has no visible dashboard navigation: ' + finalUrl);
        }
        const fragment = new URL(finalUrl).hash.slice(1);
        if (fragment && !await page.evaluate(id => Boolean(document.getElementById(id) ||
            [...document.getElementsByName(id)].length), decodeURIComponent(fragment))) {
          throw new Error('Navigation destination has no fragment target: ' + finalUrl);
        }
        clicks.push({source, label: links[index], href: new URL(href, sourceUrl).href, url: finalUrl});
      }
    }
    return {status: 'verified navigation clicks', pages: Object.keys(configuration.menus).length,
      clicks: clicks.length, urls: clicks};
  } finally {
    await browser.close();
  }
}

verify().then(result => process.stdout.write(JSON.stringify(result) + '\n')).catch(error => {
  process.stderr.write(error.message + '\n');
  process.exitCode = 1;
});
