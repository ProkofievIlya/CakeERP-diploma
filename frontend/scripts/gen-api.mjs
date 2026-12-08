// Generates TypeScript types from the OpenAPI schemas: the backend (docs/api/openapi.yaml → src/api/schema.d.ts)
// and the label service (docs/api/labels-openapi.json → src/api/labels-schema.d.ts).
//   node scripts/gen-api.mjs          → writes both files
//   node scripts/gen-api.mjs --check  → fails if one of them is out of date (CI)
// openapi-typescript is run through npx at a pinned version: as a devDependency its
// peer range (typescript ^5) conflicts with the project's TypeScript 6.
import { execFileSync, execSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const GENERATOR = 'openapi-typescript@7.13.0';
const root = fileURLToPath(new URL('..', import.meta.url));
const PAIRS = [
  [join(root, '..', 'docs', 'api', 'openapi.yaml'), join(root, 'src', 'api', 'schema.d.ts')],
  [join(root, '..', 'docs', 'api', 'labels-openapi.json'), join(root, 'src', 'api', 'labels-schema.d.ts')],
];
const check = process.argv.includes('--check');
const dir = check ? mkdtempSync(join(tmpdir(), 'api-')) : null;

/** Runs the pinned generator. Windows needs a shell for npx.cmd, so every argument is quoted there:
 *  a checkout path with spaces (C:\Projects\CakeERP) must stay one argument. */
function generate(input, output) {
  const args = ['-y', GENERATOR, input, '-o', output];
  if (process.platform === 'win32') {
    const quoted = args.map((a) => `"${a}"`).join(' ');
    execSync(`npx ${quoted}`, { stdio: 'inherit' });
  } else {
    execFileSync('npx', args, { stdio: 'inherit' });
  }
}

try {
  for (const [schema, target] of PAIRS) {
    const out = check ? join(dir, basename(target)) : target;
    generate(schema, out);
    if (!check) continue;
    if (readFileSync(out, 'utf8') !== readFileSync(target, 'utf8')) {
      console.error(`src/api/${basename(target)} застарів: виконайте \`make api-types\` (або \`npm run gen:api\`).`);
      process.exitCode = 1;
    } else {
      console.log(`Типи API актуальні: ${basename(target)}.`);
    }
  }
} finally {
  if (dir) rmSync(dir, { recursive: true, force: true });
}
