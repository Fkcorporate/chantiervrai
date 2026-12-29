// Calcule l'esquisse 3D du formulaire de création comme le navigateur (static/maison3d.js), pour les tests.
// Entrée : JSON sur stdin (liste d'options d'esquisse) ; sortie : JSON des modèles.
const fs = require('fs'), path = require('path');
global.window = global;
global.document = { readyState: 'complete', querySelector: () => null, querySelectorAll: () => [], addEventListener() {},
  body: { classList: { contains: () => false } }, documentElement: { lang: 'fr' } };
global.matchMedia = () => ({ matches: false });
new Function(fs.readFileSync(path.join(__dirname, '..', 'static', 'maison3d.js'), 'utf8'))();
const inp = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(inp.map((o) => window.Maison3D.esquisse(o))));
