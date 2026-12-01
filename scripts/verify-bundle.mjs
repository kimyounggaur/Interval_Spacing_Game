import { createHash } from "node:crypto";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { gzipSync } from "node:zlib";
import assert from "node:assert/strict";
import vm from "node:vm";
import { parse } from "acorn";

const html = readFileSync("dist/index.html", "utf8");
const bytes = Buffer.byteLength(html);
const gzipBytes = gzipSync(html).length;
// Preserve the original code/font shell budgets. Approved visual media is
// separately self-hosted and precached under an explicit total payload budget.
assert.ok(bytes <= 400 * 1024, `index.html ${bytes} bytes exceeds 400 KiB`);
assert.ok(gzipBytes <= 120 * 1024, `gzip ${gzipBytes} bytes exceeds 120 KiB`);
assert.doesNotMatch(html, /<script[^>]+src=["'][^"']+["']/i, "JavaScript must be inline");
assert.doesNotMatch(html, /<link[^>]+rel=["']stylesheet["']/i, "CSS must be inline");
assert.doesNotMatch(html, /(?:src|href)=["']https?:\/\//i, "No remote asset references");
assert.doesNotMatch(html, /@import\s+(?:url\()?\s*["']?https?:/i, "No external font imports");
assert.doesNotMatch(html, /url\(["']?https?:/i, "No external CSS assets");
assert.ok(!readdirSync("dist").includes("assets"), "No split JS/CSS assets directory");
const requiredShell = [
  "manifest.webmanifest",
  "icon.svg",
  "icon-192.png",
  "icon-512.png",
  "apple-touch-icon.png",
  "sw.js",
];
for (const file of requiredShell)
  assert.ok(statSync(`dist/${file}`).size > 0, `${file} is missing`);
const worker = readFileSync("dist/sw.js", "utf8");
assert.doesNotMatch(worker, /__BUILD_ID__/, "Cache version must match this build");

const manifest = JSON.parse(readFileSync("dist/art/media-manifest.json", "utf8"));
assert.equal(
  manifest.source_library_file_id,
  "libfile_fde3_f-72d4ed0e55e4819189fa6d041b3d8603_92460b995f488191a76771d45bb40546",
  "The remaster must use this project's approved 3D asset pack",
);
assert.equal(manifest.raster_count, 7, "All seven approved illustrations must ship");
assert.equal(manifest.svg_count, 64, "Editable source components must be retained");
assert.equal(manifest.assets.length, 7, "Media manifest must describe exactly seven illustrations");
assert.equal(manifest.sprite_count, 24, "All remastered component sprites must ship");
assert.equal(manifest.sprites.length, 24, "Media manifest must describe all remastered sprites");
assert.equal(
  readdirSync("src/assets/railway/vector").filter((file) => file.endsWith(".svg")).length,
  64,
  "All editable source vectors must remain in the repository",
);
const expectedArt = [
  "title-hero",
  "route-map",
  "meadow",
  "village",
  "mountains",
  "night-tunnel",
  "sea-bridge",
];
const readWebpSize = (buffer) => {
  assert.equal(buffer.toString("ascii", 0, 4), "RIFF");
  assert.equal(buffer.toString("ascii", 8, 12), "WEBP");
  for (let offset = 12; offset + 8 < buffer.length;) {
    const type = buffer.toString("ascii", offset, offset + 4);
    const size = buffer.readUInt32LE(offset + 4);
    const data = offset + 8;
    if (type === "VP8X")
      return [buffer.readUIntLE(data + 4, 3) + 1, buffer.readUIntLE(data + 7, 3) + 1];
    if (type === "VP8 ")
      return [buffer.readUInt16LE(data + 6) & 0x3fff, buffer.readUInt16LE(data + 8) & 0x3fff];
    if (type === "VP8L") {
      const bits = buffer.readUInt32LE(data + 1);
      return [(bits & 0x3fff) + 1, ((bits >>> 14) & 0x3fff) + 1];
    }
    offset += 8 + size + (size % 2);
  }
  throw new Error("WebP dimensions not found");
};
const expectedSprites = [
  "popo-default",
  "popo-happy",
  "popo-curious",
  "popo-counting",
  "steam-locomotive",
  "station-central",
  "station-natural",
  "tunnel",
  "destination-pennant",
  "rail-buffer-stop",
  ...["intro", "basic", "full", "ear", "mixed"].map((route) => `route-${route}`),
  ...["degree", "read", "make", "ear", "semitone"].map((kind) => `ticket-${kind}`),
  "notebook",
  "ruler",
  "stamp-full",
  "stamp-half",
];
const provenance = (source, url) => {
  assert.match(
    source.source,
    /^Interval_Railway_3D_Assets\/[\w /.-]+\.png$/,
    `${url} must trace to an approved GLB-derived render`,
  );
  assert.match(source.source_sha256, /^[a-f0-9]{64}$/, `${url} needs a source digest`);
  assert.deepEqual(source.source_dimensions, [1024, 1024], `${url} source dimensions`);
};
const urls = new Set();
function verifyMedia(entry) {
  const { url } = entry;
  assert.ok(!urls.has(url), `${url} appears more than once in the manifest`);
  urls.add(url);
  assert.ok(worker.includes(`"${url}"`), `${url} must be precached`);
  assert.ok(html.includes(url), `${url} must be consumed by the application`);
  const buffer = readFileSync(`dist${url}`);
  assert.equal(buffer.length, entry.bytes, `${url} size differs from manifest`);
  assert.equal(
    createHash("sha256").update(buffer).digest("hex"),
    entry.sha256,
    `${url} hash differs`,
  );
  assert.deepEqual(readWebpSize(buffer), [entry.width, entry.height], `${url} dimensions differ`);
  assert.equal(entry.encoding.format, "webp");
  return buffer.length;
}
let sceneBytes = 0;
for (const name of expectedArt) {
  const url = `/art/${name}.webp`;
  const entry = manifest.assets.find((asset) => asset.url === url);
  assert.ok(entry, `${url} missing in media manifest`);
  assert.ok(entry.composition?.sources?.length > 0, `${url} needs source-model provenance`);
  for (const source of entry.composition.sources) provenance(source, url);
  assert.ok(entry.width >= 1080, `${url} too small for the remastered scene`);
  assert.equal(entry.encoding.crop, false, "Complete scene composition must ship");
  sceneBytes += verifyMedia(entry);
}
let spriteBytes = 0;
for (const name of expectedSprites) {
  const url = `/art/3d/${name}.webp`;
  const entry = manifest.sprites.find((sprite) => sprite.url === url);
  assert.ok(entry, `${url} missing in media manifest`);
  provenance(entry, url);
  assert.equal(entry.encoding.crop, true, "Sprites trim only the transparent canvas");
  assert.ok(entry.width > 48 && entry.height > 48, `${url} must retain usable image resolution`);
  if (name === "station-central" || name === "station-natural") {
    assert.equal(
      entry.encoding.neutralized_labels,
      true,
      "Reusable station images must leave note labels to the theory-driven UI",
    );
    assert.match(
      entry.source_glb_sha256,
      /^[a-f0-9]{64}$/,
      "Adapted station render needs its source model digest",
    );
  }
  spriteBytes += verifyMedia(entry);
}
assert.equal(sceneBytes, manifest.total_raster_bytes, "Scene total differs from manifest");
assert.equal(spriteBytes, manifest.total_sprite_bytes, "Sprite total differs from manifest");
const mediaBytes = sceneBytes + spriteBytes;
assert.equal(mediaBytes, manifest.total_media_bytes, "Media total differs from manifest");
const shellBytes =
  bytes +
  requiredShell.reduce((total, file) => total + statSync(`dist/${file}`).size, 0) +
  statSync("dist/art/media-manifest.json").size;
const offlineBytes = shellBytes + mediaBytes;
assert.ok(
  offlineBytes <= 1.5 * 1024 * 1024,
  `Offline payload ${offlineBytes} bytes exceeds 1.5 MiB`,
);
// The build id independently reproduces the digest of all shipped non-worker
// files, so a media-only edit cannot accidentally keep an obsolete cache.
const files = (directory) =>
  readdirSync(directory).flatMap((name) => {
    const path = join(directory, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
const digest = createHash("sha256");
for (const file of files("dist")
  .filter((file) => file !== join("dist", "sw.js"))
  .sort()) {
  digest.update(relative("dist", file));
  digest.update(readFileSync(file));
}
assert.ok(
  worker.includes(`ijs-railway-${digest.digest("hex").slice(0, 12)}`),
  "Media-aware cache digest mismatch",
);
// Read and execute only the self-contained packed SVG declarations from the
// actual production script, then compare every decoded illustration to source.
const script = html.match(/<script type="module"[^>]*>([\s\S]*?)<\/script>/)?.[1];
assert.ok(script, "Inline production module is missing");
const tree = parse(script, { ecmaVersion: "latest", sourceType: "module" });
const hasRulebook = (node) =>
  node.type === "ObjectExpression" &&
  node.properties.some((property) => property.key?.value === "arrival-marks.svg");
const index = tree.body.findIndex(
  (node) =>
    node.type === "VariableDeclaration" &&
    node.declarations.some((item) => hasRulebook(item.init || {})),
);
assert.ok(index >= 0, "Packed rulebook missing from production module");
const declaration = tree.body[index];
const decoder = tree.body[index + 1];
assert.equal(decoder?.type, "ForOfStatement", "Rulebook decoder missing");
const dataName = declaration.declarations.find((item) => hasRulebook(item.init || {})).id.name;
const sandbox = {};
vm.runInNewContext(
  script.slice(declaration.start, declaration.end) +
    script.slice(decoder.start, decoder.end) +
    `globalThis.result=${dataName};`,
  sandbox,
  { timeout: 1000 },
);
const illustrations = readdirSync("src/assets/rulebook").filter((name) => name.endsWith(".svg"));
assert.equal(
  Object.keys(sandbox.result).length,
  illustrations.length,
  "Rulebook illustration count",
);
for (const name of illustrations)
  assert.equal(sandbox.result[name], readFileSync(`src/assets/rulebook/${name}`, "utf8"), name);

console.log(
  `bundle PASS: HTML ${bytes} bytes, gzip ${gzipBytes}; media ${mediaBytes}; full offline payload ${offlineBytes} bytes; 7 scenes and 24 remastered sprites`,
);
