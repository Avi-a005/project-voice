// Creates .env from .env.example with freshly generated secrets.
// If .env already exists, only generates secrets that are missing or still
// placeholders (safe to re-run after upgrades); existing values are never changed.
import { randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const target = new URL("../.env", import.meta.url);
const template = new URL("../.env.example", import.meta.url);
const PLACEHOLDER = "replace-with-output-of-setup-secrets";

const b64url = (bytes) => randomBytes(bytes).toString("base64url");
const generators = {
  SECRET_KEY: () => b64url(48),
  POSTGRES_PASSWORD: () => b64url(24),
  ENCRYPTION_KEYS: () => "k1:" + randomBytes(32).toString("base64"),
};

const created = !existsSync(target);
let content = readFileSync(created ? template : target, "utf8");
const filled = [];

for (const [name, generate] of Object.entries(generators)) {
  const line = new RegExp("^" + name + "=(.*)$", "m");
  const match = content.match(line);
  if (!match) {
    // Setting introduced by an upgrade: append it.
    content = content.replace(/\n*$/, "\n") + name + "=" + generate() + "\n";
    filled.push(name);
  } else if (match[1].trim() === "" || match[1].trim() === PLACEHOLDER) {
    content = content.replace(line, name + "=" + generate());
    filled.push(name);
  }
}

writeFileSync(target, content, { mode: 0o600 });
if (created) console.log("Created .env with generated " + filled.join(", ") + ".");
else if (filled.length) console.log("Added missing secrets to .env: " + filled.join(", ") + ".");
else console.log(".env already has all required secrets; nothing changed.");
