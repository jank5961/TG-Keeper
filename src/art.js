'use strict';
const keeperMark=`<img class="keeper-mark" alt="" src="${document.querySelector('link[rel=icon]').href}">`;
const paths={
 hello:'M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4M3 15v4q0 2 2 2h4m6 0h4q2 0 2-2v-4M8 9v1m8-1v1m-4-1v4h-1m-3 2q4 4 8 0',
 search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0M16 16l5 5',
 settings:'M4 7h7m5 0h4M4 17h3m5 0h8M16 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M12 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
 blocks:'M3 4h7v7H3zM14 14h7v7h-7zM3 14h7v7H3zM17 2l4.5 4.5L17 11l-4.5-4.5z',
 plus:'M5 12h14M12 5v14',filter:'M3 5h18M6 12h12M9 19h6',back:'M19 12H5m7-7-7 7 7 7',
 sync:'M3 10a9 9 0 0 1 15-5l2 3m0-5v5h-5M21 14a9 9 0 0 1-15 5l-2-3m0 5v-5h5',
 lock:'M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM8 10V7a4 4 0 0 1 8 0v3M12 14v3',
 sun:'M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
 moon:'M20.6 14.5A9 9 0 0 1 9.5 3.4 9 9 0 1 0 20.6 14.5Z',
 edit:'M14 5l5 5M4 15 16 3q1-1 2 0l3 3q1 1 0 2L9 20l-6 1z',
 eye:'M2 12Q12-3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
 hide:'M3 3l18 18M10 5q6-1 12 7l-3 4M6 7l-4 5q6 9 14 6M10 10a3 3 0 0 0 4 4',
 clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
 close:'M6 6l12 12M18 6 6 18',next:'M9 5l7 7-7 7',
 user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0',
 screen:'M3 4h18v13H3zM12 17v4m-4 0h8',phone:'M7 2.5h10q1 0 1 1v17q0 1-1 1H7q-1 0-1-1v-17q0-1 1-1ZM11 18h2',
 check:'M4 13l5 5L20 6',shield:'M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8 12l3 3 5-6',
 mail:'M3 5h18v14H3zM3 6l9 7 9-7',bell:'M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zM10 20q2 3 4 0',
 wifi:'M2 8q10-9 20 0M5 12q7-6 14 0M9 16q3-3 6 0M12 20v-.5',
 key:'M13 10a5.5 5.5 0 1 1 3 3l-8 8H3v-5l3-1v-3h3zM17 7h.2',
 box:'M3 7l9-4 9 4-9 4zM3 7v10l9 4 9-4V7M12 11v10',
 plane:'M2 11l20-8-7 18-4-7zM11 14 22 3'
};
const icon=name=>`<svg class="ico" aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[name]}"/></svg>`;
const avatarLetters=new Intl.Segmenter('zh',{granularity:'grapheme'});
function avatar(a){
 if(!prefs.showAvatars)return '';
 const first=avatarLetters.segment(a.name.trim()).containing(0)?.segment || '?';
 const photo=a.photoData;
 const image=typeof photo==='string' && /^data:image\/(?:png|jpeg|webp);base64,/i.test(photo)
  ? `<img src="${esc(photo)}" alt="">` : '';
 return `<span class="avatar tone-${a.id%6}" aria-hidden="true">${esc(first)}${image}</span>`;
}
// A stale or corrupt cached photo leaves the initial visible.
document.addEventListener('error',e=>{
 if(e.target.matches?.('.avatar img'))e.target.remove();
},true);
const planeArt=`<svg class="art" aria-hidden="true" viewBox="0 0 360 180" fill="none">
<defs>
 <linearGradient id="wing" x2=".8" y2=".9"><stop stop-color="#fff"/><stop offset="1" stop-color="#b8d8ff"/></linearGradient>
 <linearGradient id="fold" x2=".9" y2=".8"><stop stop-color="#74acff"/><stop offset="1" stop-color="#3866ce"/></linearGradient>
 <linearGradient id="paper" x2=".2" y2="1"><stop stop-color="#fff"/><stop offset=".65" stop-color="#e8f5ff"/><stop offset="1" stop-color="#cce3ff"/></linearGradient>
</defs>
<g opacity=".55" stroke="#639bfc" stroke-width="1.7" stroke-dasharray="5 6" stroke-linecap="round"><path d="M4 182q95-20 102-62c7-45-46-21-22 3s65 17 103-16"/></g>
<g fill="#fff" opacity=".76"><path d="M125 46q10 0 10-10 0 10 10 10-10 0-10 10 0-10-10-10M301 110q8 0 8-8 0 8 8 8-8 0-8 8 0-8-8-8"/><circle cx="64" cy="67" r="3"/><circle cx="271" cy="144" r="3"/></g>
<g class="paper"><path fill="url(#wing)" d="M127 68 293 22 183 99Z"/><path fill="url(#fold)" d="M183 99 293 22 202 141Z"/><path fill="#81acfa" d="m202 141 7-40 26 13Z"/><path fill="url(#paper)" d="M209 101 293 22 265 148Z"/><path stroke="#fff" stroke-width="1.5" d="M127 68 293 22 209 101"/></g></svg>`;
