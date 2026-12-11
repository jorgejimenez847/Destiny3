(() => {
  let active=null,mutation=false,sequence=0;
  const prefetched=new Map();
  const internal=url=>url.origin===location.origin&&!/^\/(admin|__reload__|static|media)\//.test(url.pathname)&&!/(comprobante|exportar|reporte|descargar)\//.test(url.pathname);
  const safePrefetch=url=>url.pathname==='/'||url.pathname==='/servicios/';
  const busy=value=>{document.documentElement.toggleAttribute('data-navigating',value);document.querySelector('main')?.setAttribute('aria-busy',String(value));};
  const notify=()=>{const main=document.querySelector('main'),p=document.createElement('p');p.className='notice error';p.setAttribute('role','alert');p.textContent='No se pudo comprobar el resultado. Consulta el estado antes de repetir la operación.';main?.prepend(p);};
  async function request(url,options={},push=true){
    const write=options.method==='POST';if(mutation)return;
    if(active)active.abort();active=new AbortController();const current=++sequence;mutation=write;busy(true);
    try{
      let response;
      const cached=!write&&prefetched.get(url.href);
      if(cached?.response&&Date.now()-cached.time<2000)response=cached.response.clone();
      else response=await fetch(url,{...options,credentials:'same-origin',cache:'no-store',headers:{'X-Third-Cut':'1'},signal:active.signal});
      if(write)prefetched.clear();
      let redirects=0;while(response.headers.get('Content-Type')?.includes('application/json')){if(++redirects>8)throw new Error('Demasiadas redirecciones');
        const payload=await response.json();if(!payload.redirect)throw new Error('Respuesta inválida');
        const next=new URL(payload.redirect,location.href);if(!['http:','https:'].includes(next.protocol))throw new Error('Dirección no válida');
        if(!internal(next)){location.assign(next.href);return;}
        response=await fetch(next,{credentials:'same-origin',cache:'no-store',headers:{'X-Third-Cut':'1'},signal:active.signal});
      }
      if(current!==sequence)return;
      if(!response.headers.get('Content-Type')?.includes('text/html'))throw new Error('No es una página');
      const documentNew=new DOMParser().parseFromString(await response.text(),'text/html');
      const shell=documentNew.getElementById('content-shell');if(!shell){if(!write)location.assign(response.url||url.href);else notify();return;}
      document.querySelector('#content-shell').replaceWith(shell);document.title=documentNew.title;
      // Los scripts locales de cada sección vuelven a inicializarse en el contenido nuevo.
      for(const old of shell.querySelectorAll('script')){if(old.type && !['text/javascript','application/javascript','module'].includes(old.type))continue;
        const script=document.createElement('script');if(old.src){const source=new URL(old.src,location.href);if(source.origin!==location.origin)continue;script.src=source.href;}else script.textContent=old.textContent;
        old.replaceWith(script);
      }
      const destination=new URL(response.url||url.href,location.href);
      if(url.hash&&destination.pathname===url.pathname)destination.hash=url.hash;
      if(push)history.pushState({},'',destination.href);
      window.thirdCutPageInit?.();window.scrollTo({top:0,behavior:'instant'});
      const target=destination.hash&&document.getElementById(decodeURIComponent(destination.hash.slice(1)));
      if(target)target.scrollIntoView({block:'start',behavior:'instant'});
      const heading=shell.querySelector('h1');if(heading){heading.setAttribute('tabindex','-1');heading.focus({preventScroll:true});}
    }catch(error){if(error.name!=='AbortError'){if(!write)location.assign(url.href);else notify();}}
    finally{if(current===sequence){mutation=false;busy(false);window.thirdCutPageInit?.();}}
  }
  window.thirdCutNavigate=url=>request(new URL(url,location.href));
  document.addEventListener('click',e=>{
    const a=e.target.closest('a[href]');if(!a||a.target||a.hasAttribute('download')||e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    const url=new URL(a.href,location.href);if(!internal(url)||(url.hash&&url.pathname===location.pathname&&url.search===location.search))return;
    e.preventDefault();if(!mutation)request(url);
  });
  document.addEventListener('submit',e=>{
    const form=e.target;if(!(form instanceof HTMLFormElement)||e.defaultPrevented||form.target)return;
    const url=new URL(form.action||location.href,location.href);if(!internal(url))return;
    const method=(form.method||'get').toUpperCase();if(!['GET','POST'].includes(method))return;
    e.preventDefault();if(mutation)return;
    const data=new FormData(form);if(e.submitter?.name)data.append(e.submitter.name,e.submitter.value);
    if(method==='GET'){url.search=new URLSearchParams(data).toString();request(url);}
    else request(url,{method:'POST',body:data});
  });
  document.addEventListener('pointerover',e=>{
    const a=e.target.closest('a[href]');if(!a||navigator.connection?.saveData)return;
    const url=new URL(a.href,location.href);if(!internal(url)||!safePrefetch(url)||prefetched.has(url.href)||mutation)return;
    const entry={time:Date.now(),response:null};prefetched.set(url.href,entry);
    fetch(url,{credentials:'same-origin',cache:'no-store',headers:{'X-Third-Cut':'1'}}).then(r=>{if(r.ok)entry.response=r;else prefetched.delete(url.href);}).catch(()=>prefetched.delete(url.href));
    setTimeout(()=>{if(prefetched.get(url.href)===entry)prefetched.delete(url.href);},2000);
  });
  addEventListener('popstate',()=>{prefetched.clear();request(new URL(location.href),{},false);});
})();
