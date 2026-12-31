// Exports submissions with ODK Central's own code: node central_export.js BACKEND form.xml out.zip split paths submission.xml...
// BACKEND is a copy of getodk/central-backend with its packages installed. split and paths are 0 or 1.
const [, , backend, form, out, split, paths, ...submissions] = process.argv;
const fs = require('fs');
const path = require('path');
const { Readable } = require('stream');
const load = (name) => require(path.resolve(backend, 'lib', name));
const { streamBriefcaseCsvs } = load('data/briefcase');
const { getFormFields } = load('data/schema');
const { zipStreamFromParts } = load('util/zip');

const field = (f) => Object.assign(Object.create({ with(more) { return field({ ...this, ...more }); } }), f);

(async () => {
  const xform = fs.readFileSync(form, 'utf8');
  const fields = (await getFormFields(xform)).map(field);
  const id = xform.match(/<instance>\s*<[^>]*?\sid="([^"]*)"/)[1];
  const rows = submissions.map((file, i) => {
    const xml = fs.readFileSync(file, 'utf8');
    return {
      xml, instanceId: xml.match(/<instanceID>([^<]*)</)[1], createdAt: new Date(Date.UTC(2024, 0, 1, 0, 0, i)), def: { localKey: null }, deviceId: 'phone',
      aux: { submitter: { id: 5, displayName: 'Someone, "A"' }, attachment: { present: 0, expected: 0 }, encryption: {}, edit: { count: 0 }, exports: { formVersion: '1' } }
    };
  });
  const chosen = {};
  for (const f of fields.filter((x) => x.selectMultiple)) {
    const values = rows.flatMap((r) => [...r.xml.matchAll(new RegExp(`<${f.name}>([^<]*)<`, 'g'))].flatMap((m) => m[1].split(/\s+/).filter(Boolean)));
    chosen[f.path] = [...new Set(values)];
  }
  const parts = streamBriefcaseCsvs(Readable.from(rows), fields, id, split === '1' ? chosen : null, null, false, { groupPaths: paths === '1' });
  zipStreamFromParts(parts).pipe(fs.createWriteStream(out));
})();
