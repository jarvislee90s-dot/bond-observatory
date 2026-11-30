import {test} from 'node:test';
import assert from 'node:assert/strict';
import {sortPickerItems, compareChinese} from './pickerSort.js';
test('picker order is deterministic across issuers, dates, codes and curve tenors',()=>{
 const items=[{id:'z',issuer:'中信',code:'z'}, {id:'b',issuer:'阿里',interestStart:'2020-01-01',code:'b'}, {id:'a',issuer:'阿里',interestStart:'2020-01-01',code:'a'}, {id:'m',issuer:'阿里',code:'m'}, {id:'c10',kind:'curve',family:'甲',tenor:10},{id:'c2',kind:'curve',family:'甲',tenor:2}];
 const expected=['a','b','m','z','c2','c10'];
 assert.deepEqual(sortPickerItems(items).map(x=>x.id),expected);
 assert.deepEqual(sortPickerItems([...items].reverse()).map(x=>x.id),expected);
 assert.ok(compareChinese('阿里','中信')<0);
});
