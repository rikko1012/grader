/* CSV transport for a member's local file. Never upload the template or
   interpret its cells as HTML, links or instructions. Keep trailing empties. */
(function (root) {
  'use strict';
  const MAX = 2 * 1024 * 1024, ROWS = 10000, COLS = 128, CELLS = 180000, WIDTH = 8192;
  const invalid = () => {throw new Error('Use an unmodified UTF-8 CSV with complete rows and standard quotes.');};
  const tooBig = () => {throw new Error('Choose a smaller CSV, up to 2 MB and 10,000 rows.');};
  function bounded(text) {
    // A UTF-16 code unit occupies at most three bytes in UTF-8. Check
    // actual bytes near the limit, including CSV quotes and CRLF.
    if (text.length > MAX || (text.length > MAX/3 && new TextEncoder().encode(text).byteLength > MAX)) tooBig();
    return text;
  }
  function safe(value) {
    if (typeof value !== 'string') invalid();
    if (value.length > WIDTH) tooBig();
    // Ignore whitespace and directional/invisible characters for the formula check.
    // Exact negative numbers occur in prices and historic scores. No expressions.
    const first = value.normalize('NFKC').replace(/^[\s\p{Cf}]+/u,'');
    if (/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufeff\ufffd\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(value) ||
        (/^[=+@-]/.test(first) && !/^[+-](?:\d+(?:\.\d*)?|\.\d+)\s*$/.test(first))) {
      throw new Error('Check the CSV for formulas or unsafe characters. Export values only.');
    }
    return value;
  }

  function parse(text) {
    if (typeof text !== 'string' || !text.length) invalid();
    bounded(text);
    if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
    if (!text || text.includes('\ufeff')) invalid();
    let rows = [], row = [], i = 0, cells = 0;
    const n = text.length;
    while (true) {
      if (++cells > CELLS || row.length === COLS || rows.length === ROWS) tooBig();
      let field = '';
      if (text[i] === '"') {
        let start = ++i;
        while (true) {
          const end = text.indexOf('"',i);
          if (end < 0) invalid();
          if (field.length + end - start > WIDTH) tooBig();
          field += text.slice(start,end);
          i = end + 1;
          if (text[i] !== '"') break;
          field += '"';
          start = ++i;
        }
        if (i < n && text[i] !== ',' && text[i] !== '\n' && text[i] !== '\r') invalid();
      } else {
        const start = i;
        while (i < n && text[i] !== ',' && text[i] !== '\r' && text[i] !== '\n') {
          if (text[i++] === '"') invalid();
        }
        field = text.slice(start,i);
      }
      row.push(safe(field));
      if (text[i] === ',') {i++; continue;}
      rows.push(row);
      if (i === n) break;
      if (text[i++] === '\r' && text[i] === '\n') i++;
      if (i === n) break;
      row = [];
    }
    return rows;
  }
  function stringify(rows) {
    if (!Array.isArray(rows) || !rows.length) invalid();
    if (rows.length > ROWS) tooBig();
    let length = 0, count = 0;
    const lines = Array.from(rows, row => {
      if (!Array.isArray(row) || !row.length) invalid();
      if (row.length > COLS || (count += row.length) > CELLS) tooBig();
      const line = Array.from(row, cell => {
        const s = safe(cell);
        return /[",\n\r]|^\s|\s$/.test(s) ? '"' + s.replace(/"/g,'""') + '"' : s;
      }).join(',');
      if ((length += line.length + 2) > MAX) tooBig();
      return line;
    });
    return bounded(lines.join('\r\n') + '\r\n');
  }
  async function read(file) {
    if (!Number.isSafeInteger(file?.size) || file.size <= 0 || typeof file.name !== 'string' || !/\.csv$/i.test(file.name)) invalid();
    if (file.size > MAX) tooBig();
    try {
      const bytes = await file.arrayBuffer();
      if (bytes.byteLength > MAX) tooBig();
      if (bytes.byteLength !== file.size) invalid();
      const text = new TextDecoder('utf-8',{fatal:true}).decode(bytes);
      // TextDecoder already removes one leading UTF-8 signature.
      if (!text || text.includes('\ufeff')) invalid();
      return text;
    } catch (_) {invalid();}
  }
  root.PGDfsCSV = Object.freeze({parse,stringify,read});
  if (typeof module === 'object' && module.exports) module.exports = root.PGDfsCSV;
})(globalThis);
