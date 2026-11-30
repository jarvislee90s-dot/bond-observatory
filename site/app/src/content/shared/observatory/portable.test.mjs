import test from 'node:test';
import assert from 'node:assert/strict';
import {gzipSync} from 'node:zlib';
import {portableRequest} from './portable.js';

test('portable request decompresses only the requested shard and rejects missing paths', async()=>{
 const payload={'data/a.json':gzipSync(Buffer.from('{"ok":true}')).toString('base64')};
 const request=portableRequest(payload);
 assert.deepEqual(await (await request('./data/a.json')).json(),{ok:true});
 assert.equal((await request('./data/missing.json')).status,404);
});

test('portable request returns the decompressed appendix as HTML', async()=>{
 const request=portableRequest({'appendix/legacy.html':gzipSync(Buffer.from('<h1>Appendix</h1>')).toString('base64')});
 assert.equal(await (await request('./appendix/legacy.html')).text(),'<h1>Appendix</h1>');
});
