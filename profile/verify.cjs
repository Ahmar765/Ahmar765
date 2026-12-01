/* Development-only browser QA: npm install --no-save playwright, then node profile/verify.cjs.
   SVG output never contains this JavaScript. PLAYWRIGHT_MODULE/CHROME_PATH are optional. */
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root=path.resolve(__dirname,'..');
const out=path.join(root,'build','profile-qa');
fs.mkdirSync(out,{recursive:true});
const manifest=JSON.parse(fs.readFileSync(path.join(__dirname,'cards','manifest.json'),'utf8'));

async function compareImages(page,first,second){
  const a=fs.readFileSync(first),b=fs.readFileSync(second);
  if(a.equals(b))return {match:true,maxChannelDelta:0,changedPixels:0};
  return await page.evaluate(async({a,b})=>{
    const one=new Image(),two=new Image();
    one.src='data:image/png;base64,'+a;two.src='data:image/png;base64,'+b;
    await Promise.all([one.decode(),two.decode()]);
    const canvas=document.createElement('canvas');canvas.width=one.width;canvas.height=one.height;
    const ctx=canvas.getContext('2d',{willReadFrequently:true});
    ctx.drawImage(one,0,0);const x=ctx.getImageData(0,0,one.width,one.height).data;
    ctx.clearRect(0,0,one.width,one.height);ctx.drawImage(two,0,0);const y=ctx.getImageData(0,0,one.width,one.height).data;
    let maxChannelDelta=0,changedPixels=0;
    for(let i=0;i<x.length;i+=4){let delta=0;for(let c=0;c<4;c++)delta=Math.max(delta,Math.abs(x[i+c]-y[i+c]));if(delta)changedPixels++;maxChannelDelta=Math.max(maxChannelDelta,delta)}
    // Browser compositing can round a colour by one level at a single edge pixel.
    return {match:maxChannelDelta<=2 && changedPixels<=Math.max(2,one.width*one.height*.0001),maxChannelDelta,changedPixels};
  },{a:a.toString('base64'),b:b.toString('base64')});
}

(async()=>{
  // Browser-level flag covers SVG image subdocuments as well as top-level documents.
  const browser=await chromium.launch({headless:true,args:['--force-prefers-reduced-motion'],...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
  const page=await browser.newPage({viewport:{width:1280,height:900},deviceScaleFactor:1});
  const errors=[];const reports=[];
  page.on('pageerror',e=>errors.push(e.message));
  if(process.argv.includes('--compare-only')){
    const report=JSON.parse(fs.readFileSync(path.join(out,'report.json'),'utf8'));
    for(const item of report.reports){
      item.sandboxPixels=await compareImages(page,path.join(out,item.file+'.png'),path.join(out,'image-'+item.file+'.png'));
      item.sandboxMatch=item.sandboxPixels.match;
    }
    fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,2));
    await browser.close();
    console.log(JSON.stringify({sandboxMatch:report.reports.every(x=>x.sandboxMatch),maxChannelDelta:Math.max(...report.reports.map(x=>x.sandboxPixels.maxChannelDelta))}));
    if(report.reports.some(x=>!x.sandboxMatch))process.exitCode=1;
    return;
  }
  for(const card of manifest.cards){
    await page.setViewportSize({width:card.width,height:card.height});
    await page.emulateMedia({reducedMotion:'reduce'});
    await page.goto(pathToFileURL(path.join(__dirname,'cards',card.file)).href,{waitUntil:'load',timeout:20000});
    await page.evaluate(async()=>{await document.fonts.ready;return true});
    const metrics=await page.evaluate(()=>{
      const svg=document.documentElement;
      const visible=Array.from(document.querySelectorAll('.still text'));
      const texts=visible.map(n=>{
        const b=n.getBoundingClientRect();
        return {text:n.textContent,x:b.x,y:b.y,w:b.width,h:b.height,actual:n.getComputedTextLength(),size:parseFloat(getComputedStyle(n).fontSize)};
      }).filter(n=>n.w>0&&n.h>0);
      const outside=texts.filter(n=>n.x<0||n.y<0||n.x+n.w>svg.width.baseVal.value+.5||n.y+n.h>svg.height.baseVal.value+.5);
      const overlaps=[];
      for(let i=0;i<texts.length;i++)for(let j=i+1;j<texts.length;j++){
        const a=texts[i],b=texts[j];
        if(Math.min(a.x+a.w,b.x+b.w)-Math.max(a.x,b.x)>2 && Math.min(a.y+a.h,b.y+b.h)-Math.max(a.y,b.y)>3) overlaps.push([a.text,b.text]);
      }
      return {texts,outside,overlaps,reducedVisible:getComputedStyle(document.querySelector('.still')).display,animatedHidden:getComputedStyle(document.querySelector('.motion')).display};
    });
    const widths=metrics.texts.map(t=>{
      const expected=card.text.find(n=>n.text===t.text&&n.size===t.size);
      return expected?{text:t.text,error:Math.abs(expected.width-t.actual)}:null;
    }).filter(Boolean);
    await page.screenshot({path:path.join(out,card.file+'.png'),animations:'disabled',timeout:20000});
    // Every SVG also loads as an image, matching GitHub's image-only sandbox.
    const encoded=fs.readFileSync(path.join(__dirname,'cards',card.file)).toString('base64');
    await page.goto('about:blank');
    await page.setContent(`<body style="margin:0"><img width="${card.width}" height="${card.height}" src="data:image/svg+xml;base64,${encoded}"></body>`);
    await page.evaluate(async()=>{await document.images[0].decode();return true});
    await page.screenshot({path:path.join(out,'image-'+card.file+'.png'),timeout:20000});
    const sandboxPixels=await compareImages(page,path.join(out,card.file+'.png'),path.join(out,'image-'+card.file+'.png'));
    const sandboxMatch=sandboxPixels.match;
    await page.emulateMedia({reducedMotion:'no-preference'});
    await page.goto(pathToFileURL(path.join(__dirname,'cards',card.file)).href,{waitUntil:'load',timeout:20000});
    await page.evaluate(()=>{
      document.documentElement.setCurrentTime(7.5);
      for(const a of document.getAnimations()){try{a.currentTime=7500;a.pause()}catch{}}
      return true;
    });
    await page.screenshot({path:path.join(out,'animated-'+card.file+'.png'),timeout:20000});
    reports.push({file:card.file,outside:metrics.outside,overlaps:metrics.overlaps,maxWidthError:Math.max(0,...widths.map(w=>w.error)),reducedVisible:metrics.reducedVisible,animatedHidden:metrics.animatedHidden,sandboxMatch,sandboxPixels});
    console.log(card.file,JSON.stringify(reports.at(-1)));
  }
  // Static files must load without any animation elements.
  const staticDir=path.join(root,'build','profile-static');
  if(fs.existsSync(staticDir))for(const card of manifest.cards){
    await page.goto(pathToFileURL(path.join(staticDir,card.file)).href,{waitUntil:'load',timeout:20000});
    const count=await page.locator('animate,animateTransform,animateMotion,set').count();
    if(count)errors.push(`Static ${card.file} still has ${count} animation nodes`);
  }
  fs.writeFileSync(path.join(out,'report.json'),JSON.stringify({reports,errors},null,2));
  await browser.close();
  if(errors.length||reports.some(r=>r.outside.length||r.overlaps.length||r.maxWidthError>1||r.reducedVisible==='none'||r.animatedHidden!=='none'||!r.sandboxMatch))process.exitCode=1;
})().catch(e=>{console.error(e);process.exit(1)});
