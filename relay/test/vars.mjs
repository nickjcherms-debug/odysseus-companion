// The Worker's account with the models from wrangler.toml, as Cloudflare runs it. Tests can override any of them.
import { readFileSync } from "node:fs";
import { Account as Real } from "../src/account.js";

const read = (f) => readFileSync(new URL(f, import.meta.url), "utf8");
export const vars = (toml) => Object.fromEntries([...toml.matchAll(/^([A-Z0-9_]+) = "([^"]*)"/gm)].map((m) => [m[1], m[2]]));
export const VARS = vars(read("../wrangler.toml"));
export const ROOT = read("../../wrangler.toml");
export const RELAY = read("../wrangler.toml");
export { sha256Hex } from "../src/account.js";
export class Account extends Real {
  constructor(ctx, env) { super(ctx, { ...VARS, ...env }); }
}
