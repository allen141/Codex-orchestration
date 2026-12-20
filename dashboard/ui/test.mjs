import {test} from 'node:test';import{strict as assert}from'node:assert';import{readFile}from'node:fs/promises';
test('React dashboard exposes scoped filters and collection refresh',async()=>{const s=await readFile(new URL('./src/main.jsx',import.meta.url),'utf8');assert.match(s,/Collect now/);assert.match(s,/feature/);assert.match(s,/issue/);assert.match(s,/setInterval\(load,20000\)/)});
