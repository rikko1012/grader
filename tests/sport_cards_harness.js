'use strict';
/* Runs single functions of the page's own files, cut out by name, in a scope made of the values a test hands in.
   Usage: const {load} = require('./sport_cards_harness'); const f = load('web/upgrade-hub.js', ['leanTitle'], env).leanTitle */
const fs = require('node:fs'), path = require('node:path');
const read = f => fs.readFileSync(path.join(__dirname, '..', f), 'utf8').replace(/\r\n/g, '\n');
/* from the declaration to the brace, bracket or semicolon that ends it; strings, templates, comments and regexes are stepped over */
function cut(src, name) {
  const at = src.search(new RegExp('^[ \\t]*(?:export )?(?:async )?(?:function ' + name.replace('$', '\\$') + '\\(|(?:const|let|var) ' + name.replace('$', '\\$') + ' ?=)', 'm'));
  if (at < 0) throw new Error('not found: ' + name);
  const fn = /^[ \t]*(?:export )?(?:async )?function /.test(src.slice(at, at + 40));
  const stack = []; let i = src.indexOf(name, at) + name.length, last = '';
  for (; i < src.length; i++) {
    const c = src[i], top = stack[stack.length - 1];
    if (top === '`') { if (c === '\\') i++; else if (c === '`') { stack.pop(); last = '`'; } else if (c === '$' && src[i + 1] === '{') { stack.push('{'); i++; last = '{'; } continue; }
    if (c === '"' || c === "'") { for (i++; src[i] !== c; i++) if (src[i] === '\\') i++; last = c; continue; }
    if (c === '`') { stack.push('`'); continue; }
    if (c === '/' && src[i + 1] === '/') { i = src.indexOf('\n', i); continue; }
    if (c === '/' && src[i + 1] === '*') { i = src.indexOf('*/', i) + 1; continue; }
    if (c === '/' && (/[(,=:[!&|?{};+\-*%<>~^]/.test(last) || /\breturn\s*$/.test(src.slice(i - 8, i)))) {
      let set = false;
      for (i++; set || src[i] !== '/'; i++) { if (src[i] === '\\') i++; else if (src[i] === '[') set = true; else if (src[i] === ']') set = false; }
      while (/[a-z]/.test(src[i + 1])) i++;
      last = '/'; continue;
    }
    if ('([{'.includes(c)) stack.push(c);
    else if (')]}'.includes(c)) { stack.pop(); if (fn && c === '}' && !stack.length) return src.slice(at, i + 1); }
    else if (c === ';' && !stack.length) return src.slice(at, i + 1);
    if (!/\s/.test(c)) last = c;
  }
  throw new Error('no end: ' + name);
}
function load(file, names, env = {}) {
  const src = read(file), code = names.map(n => cut(src, n)).join('\n').replace(/^export /gm, '').replace(/^([ \t]*)(?:const|let) /gm, '$1var ');
  const scope = new Proxy(env, {has: (t, k) => typeof k === 'string' && !(k in globalThis && !(k in t)) && !names.includes(k),
    get: (t, k) => k === Symbol.unscopables ? undefined : k in t ? t[k] : () => ''});
  return new Function('__env', 'with(__env){return (function(){' + code + '\nreturn {' + names.join(',') + '};})();}')(scope);
}
module.exports = {read, cut, load};
