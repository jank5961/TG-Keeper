import { readFile,writeFile } from 'node:fs/promises';
const read = name=>readFile(new URL('./src/'+name,import.meta.url),'utf8');
const css=await read('ui.css');
const js="const desktop=false;\n"+(await Promise.all(['art.js','model.js','devices.js','groups.js','app.js','order.js','dialogs.js'].map(read))).join('\n');
const html=(await read('shell.html')).replace('__KEEPER_MARK__',Buffer.from(await read('keeper.svg')).toString('base64'))
 .replace('/*STYLE*/',()=>css).replace('/*APP*/',()=>js);
await writeFile(new URL('./TG Keeper.html',import.meta.url),html);

