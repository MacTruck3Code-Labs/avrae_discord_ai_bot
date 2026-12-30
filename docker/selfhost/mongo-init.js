// Idempotent bootstrap. Never reset users/passwords on an existing volume.
const fs = require("fs");
const root = fs.readFileSync("/run/secrets/mongo_root", "utf8").trim();
const app = fs.readFileSync("/run/secrets/mongo_app", "utf8").trim();
if (!/^[a-f0-9]{64}$/.test(root) || !/^[a-f0-9]{64}$/.test(app)) quit(1);
const uri = "mongodb://bootstrap_admin:" + root + "@mongo:27017/admin?directConnection=true";
let conn;
for (let i = 0; i < 60; i++) {
  try {
    const candidate = new Mongo(uri);
    if (candidate.getDB("admin").runCommand({ping: 1}).ok === 1) { conn = candidate; break; }
  } catch (_) {}
  sleep(1000);
}
if (!conn) quit(1);
const admin = conn.getDB("admin");
try {
  const status = admin.runCommand({replSetGetConfig: 1});
  if (status.ok !== 1) throw status;
  if (status.config._id !== "avrae-rs" || status.config.members.length !== 1 ||
      status.config.members[0].host !== "mongo:27017") quit(1);
} catch (err) {
  if (err.code !== 94 && err.codeName !== "NotYetInitialized") quit(1);
  const initiated = admin.runCommand({replSetInitiate: {_id: "avrae-rs", members: [{_id: 0, host: "mongo:27017"}]}});
  if (initiated.ok !== 1) quit(1);
}
let primary = false;
for (let i = 0; i < 60; i++) {
  try { if (admin.runCommand({hello: 1}).isWritablePrimary) { primary = true; break; } } catch (_) {}
  sleep(1000);
}
if (!primary) quit(1);
const db = conn.getDB("avrae");
const current = db.getUser("avrae_app");
if (!current) db.createUser({user: "avrae_app", pwd: app, roles: [{role: "readWrite", db: "avrae"}]});
else if (current.roles.length !== 1 || current.roles[0].role !== "readWrite" || current.roles[0].db !== "avrae") quit(1);
try {
  const test = new Mongo("mongodb://avrae_app:" + app + "@mongo:27017/avrae?directConnection=true");
  if (test.getDB("avrae").runCommand({ping: 1}).ok !== 1) quit(1);
} catch (_) { quit(1); }
print("Mongo replica set and scoped app user ready");
