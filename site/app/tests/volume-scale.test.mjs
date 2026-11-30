import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {volumeLaneMax,volumePosition} from '../src/content/shared/observatory/volumeScale.js';
test('each lane scales to its own visible maximum including enabled overlays',()=>{
 const first=[{value:5},{value:2,ma5:8}];
 const second=[{value:3000},{value:20}];
 assert.equal(volumePosition(5,volumeLaneMax(first)),1);
 assert.equal(volumePosition(3000,volumeLaneMax(second)),1);
 assert.equal(volumeLaneMax(first,{ma5:true}),8);
});

test('all zero lanes have a finite baseline',()=>{
 assert.equal(volumePosition(0,volumeLaneMax([{value:null},{value:0}])),0);
});
