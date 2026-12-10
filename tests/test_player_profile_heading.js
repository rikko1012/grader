const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('web/v3/player.js', 'utf8');
const start = source.indexOf('  function prof3Html(');
const end = source.indexOf('  /* NBA / NFL:', start);
const context = vm.createContext({
  GTITLE: {tennis: 'Surface and format', nba: 'Role and minutes'},
  factsOf: (_r, doc) => doc.facts,
  esc: String
});
vm.runInContext(source.slice(start, end), context);
function title(sport, keys) {
  return context.prof3Html({sport}, {facts: keys.map(k => ({k, v:'example'}))});
}
assert.match(title('tennis', ['Surface', 'Format']), /<h4>Surface and format<\/h4>/);
assert.match(title('tennis', ['Aces']), /<h4>Player context<\/h4>/);
assert.match(title('tennis', ['Surface']), /<h4>Surface and player context<\/h4>/);
assert.match(title('tennis', ['Best of']), /<h4>Format and player context<\/h4>/);
assert.equal(title('tennis', []), '');
assert.match(title('nba', ['Minutes']), /<h4>Role and minutes<\/h4>/);
console.log('Player profile headings: complete, partial and missing facts passed');
