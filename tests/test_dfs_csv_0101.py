"""Offline contracts for the common CSV reader and entry-copy encoder."""
from pathlib import Path
import shutil
import subprocess

import pytest


def check(body):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required")
    program = r"""
const assert=require('node:assert/strict');
const C=require('./web/v3/dfs-csv.js'), {parse,stringify,read}=C;
assert.equal(globalThis.PGDfsCSV,C);
const MAX=2097152;
const raw=value=>'"'+value.replace(/"/g,'""')+'"';
const round=rows=>assert.deepEqual(parse(stringify(rows)),rows);
const error=e=>e instanceof Error && !/Alice|Private|Secret|@invalid|970000001/.test(e.message);
(async()=>{
""" + body + """
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", program], cwd=Path(__file__).resolve().parents[1],
                            encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_quotes_blanks_crlf_and_non_english_roundtrip():
    check(r'''
const names=['Luka Dončić','Nikola Jokić','李夢','Сергей','김하성','José Ramírez',
  'A. O’Neil, Jr.','اللاعب سالم','Le\u0301on','𠀋','Équipe ⚽'];
const table=[['Entry ID','C','C','','Instructions'],['970000001','','','',
  'First line\r\nSecond "quoted" line\nThird, line'],[''],[' a ','\tb','a\r',',','"'],names];
round(table);
assert.deepEqual(parse('\ufeff'+stringify(table)),table);
assert.equal(stringify([['a',' spaced','trailing ','say "hello"','a,b','','']]),
  'a," spaced","trailing ","say ""hello""","a,b",,\r\n');
for(const eol of ['\r','\r\n','\n']){
  const text='a,b,'+eol+eol+'c,,'+eol;
  assert.deepEqual(parse(text),[['a','b',''],[''],['c','','']]);
}
assert.deepEqual(parse('"","a""b",'),[['','a"b','']]);
assert.deepEqual(parse('a,b\r\n\r\n'),[['a','b'],['']]);
assert.deepEqual(parse('a,b\r\n'),[['a','b']]);
assert.deepEqual(parse('\n'),[['']]);
round([['0','001','-120','+110','+.5','-0.5','+3.','0.0',' A+B ','under-7','a@b']]);
''')


def test_malformed_cells_and_sparse_structures_do_not_create_rows():
    check(r"""
for(const value of [null,undefined,1,{},[],true,'','\ufeff','\ufeff\ufeffA','A,\ufeffB','A"x"',
    'a,"unclosed','"x" y','"x"\t','"x""','a, "x"','a,\n"b"c','\ud800','\udfff']){
  assert.throws(()=>parse(value),error);
}
for(const value of [null,undefined,1,{},true,[],[[]],['x'],[1],[[1]],[[true]],[[undefined]],
    [[null]],[[{}]],Array(1),[Array(3)],[['a',,'c']],[['\ufeffAlice']],[['a\ufeffb']],[['\ud800']]]){
  assert.throws(()=>stringify(value),error);
}
""")


def test_formula_protection_applies_to_import_and_download():
    check(r"""
const unsafe=['=1+1','+1+2','-2+2','-1/4','+1e6','+1,000','--1','-.','+',
    '@SUM(A1)','  =HYPERLINK("Alice@invalid")','\t-Private','\r\n+Secret',
    '\u200b=WEBSERVICE("Alice")','\u00a0\u200d\u3000@cmd','\u2060﹢SUM(1)',
    '＝2+2','＠cmd','﹣1+1','\u202aPrivate','\u2069Alice','a\ufffd','a\u0000b','A\u007f','A\u0085'];
for(const value of unsafe){
  assert.throws(()=>parse('first,'+raw(value)+',last'),error,JSON.stringify(value));
  assert.throws(()=>stringify([['first',value,'last']]),error,JSON.stringify(value));
}
for(const text of ['name,=Secret','+2+3','one, @cmd','a\n\t=A1','\ufeff=1+1'])
  assert.throws(()=>parse(text),error);
""")


def test_exact_cell_row_and_column_limits():
    check(r"""
const cells=Array.from({length:1500},()=>Array(120).fill(''));
round(cells); // 180,000 cells, below both independent row and column caps
const tooMany=stringify(cells).slice(0,-2)+',\r\n';
cells[0].push('');
assert.throws(()=>parse(tooMany),/smaller CSV/);
assert.throws(()=>stringify(cells),/smaller CSV/);
round(Array.from({length:10000},()=>['']));
round([Array(128).fill('value')]);
assert.throws(()=>parse('\n'.repeat(10001)),/smaller CSV/);
assert.throws(()=>stringify(Array(10001).fill([''])),/smaller CSV/);
assert.throws(()=>parse(','.repeat(128)),/smaller CSV/);
assert.throws(()=>stringify([Array(129).fill('')]),/smaller CSV/);
for(const char of ['A','"','é']){
  const text=char.repeat(8192);
  round([[text]]);
  assert.throws(()=>stringify([[text+char]]),/smaller CSV/);
  assert.throws(()=>parse(raw(text+char)),/smaller CSV/);
}
""")


def test_total_utf8_bytes_include_quoting_and_terminators():
    check(r"""
for(const value of ['a'.repeat(8190),'é'.repeat(4095),'"'.repeat(4094)]){
  const table=Array.from({length:256},()=>[value]);
  const text=stringify(table);
  assert.equal(Buffer.byteLength(text),MAX);
  assert.deepEqual(parse(text),table);
  const longer=text.replace(/\r\n/,'x\r\n');
  assert.throws(()=>parse(longer),/smaller CSV/);
  table[0][0]+='x';
  assert.throws(()=>stringify(table),/smaller CSV/);
}
""")


def test_utf8_file_reader_size_encoding_extension_and_single_signature():
    check(r"""
const make=(content,options={})=>{
  const b=Buffer.from(content);
  return {size:b.length,name:'Private.CSV',arrayBuffer:async()=>b.buffer.slice(b.byteOffset,b.byteOffset+b.byteLength),...options};
};
const text='name,points\r\nDončić,+15\r\n李夢,-2\r\n';
assert.equal(await read(make('\ufeff'+text)),text);
assert.deepEqual(parse(await read(make(text))),[['name','points'],['Dončić','+15'],['李夢','-2']]);
assert.equal((await read(make('a'.repeat(MAX)))).length,MAX);
for(const source of [null,{},make(''),make('x',{size:-1}),make('x',{size:20}),make('x',{name:'Secret.csv.exe'}),
  make('x',{name:'Alice.xlsx'}),make([0xff,0xfe]),make([0xe2,0x82]),make('\ufeff'),
  make('\ufeff\ufeff'+text),make('a\ufeffb'),make('x',{arrayBuffer:async()=>{throw Error('Private')}}),
  make('x'.repeat(MAX+1),{size:MAX})]){
    await assert.rejects(()=>read(source),error);
}
let touched=false;
await assert.rejects(()=>read({size:MAX+1,name:'Private.csv',arrayBuffer:async()=>{touched=true;}}),/smaller CSV/);
assert.equal(touched,false);
""")
