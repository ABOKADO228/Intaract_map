import { readdir, readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { build } from 'esbuild';
import { join } from 'node:path';

const bundle = await build({ entryPoints: ['src/offline_layer.js'], bundle: true, format: 'iife', globalName: 'IntaractOffline', target: 'chrome69', minify: true,
    outfile: '../../desktop/src/my_package/html_templates/assets/js/offline-map.js', legalComments: 'eof', metafile: true });
const packages = new Set(Object.keys(bundle.metafile.inputs).filter(p => p.startsWith('node_modules/')).map(p => {
    const parts = p.split('/'); return parts.slice(0, parts[1].startsWith('@') ? 3 : 2).join('/');
}));
const licenses = [];
for (const directory of packages) {
    const names = (await readdir(directory)).filter(n => /^licen[cs]e/i.test(n));
    for (const name of names) licenses.push(`\n--- ${directory} ---\n${await readFile(join(directory,name),'utf8')}`);
}
const licensePath = '../../desktop/src/my_package/html_templates/assets/js/offline-map.LICENSE.txt';
await writeFile(licensePath, licenses.join('\n'));
await writeFile('dist/offline-map.LICENSE.txt', licenses.join('\n'));
const assets = (await readdir('dist/assets')).filter(p => !p.endsWith('.map')).map(p => `./assets/${p}`);
const version = createHash('sha256').update(await readFile('dist/index.html')).digest('hex').slice(0, 16);
await writeFile('dist/sw.js', `
const CACHE = 'intaract-shell-${version}';
const ASSETS = ${JSON.stringify(['./', './index.html', './icon.svg', ...assets])};
self.addEventListener('install', event => { event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(ASSETS))); });
self.addEventListener('activate', event => { event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k.startsWith('intaract-shell-') && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', event => {
    const url = new URL(event.request.url);
    if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
    const local = new URL(event.request.url).href;
    const assets = ASSETS.map(p => new URL(p, self.registration.scope).href);
    // Never cache API responses or credentials, even when API and app share an origin.
    if (!assets.includes(local)) return;
    event.respondWith(caches.open(CACHE).then(async cache => (await cache.match(event.request)) || fetch(event.request)));
});
`);
