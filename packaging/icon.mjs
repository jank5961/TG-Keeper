// Rasterize the same local SVG used in the app, then encode the Windows sizes.
import {readFile} from 'node:fs/promises';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright-core';

const root=fileURLToPath(new URL('../',import.meta.url));
const svg=await readFile(new URL('../src/keeper.svg',import.meta.url),'base64');
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage();
 const png=await page.evaluate(async data=>{
  const image=new Image();
  image.src='data:image/svg+xml;base64,'+data;
  await image.decode();
  const canvas=document.createElement('canvas');
  canvas.width=canvas.height=1024;
  canvas.getContext('2d').drawImage(image,0,0,1024,1024);
  return canvas.toDataURL().split(',')[1];
 },svg);
 execFileSync('.venv/Scripts/python.exe',['-c',`
import io, sys
from PIL import Image
image = Image.open(io.BytesIO(sys.stdin.buffer.read()))
image.save('src/keeper.ico', sizes=[(n,n) for n in (16,20,24,32,40,48,64,128,256)])
`],{cwd:root,input:Buffer.from(png,'base64')});
}finally{await browser.close()}
