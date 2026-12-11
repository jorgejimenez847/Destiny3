
(() => {
  let intervals=[];
  let paymentForm=null,paymentAbort=null,paymentTimer=null;
  function configurarPago() {
    const form=document.querySelector('[data-payment-check]');
    if(form===paymentForm)return;
    paymentAbort?.abort();clearTimeout(paymentTimer);paymentForm=form;
    if(!form)return;
    const status=document.querySelector('[data-payment-status]'),button=form.querySelector('button');
    let attempts=0,running=false;
    const recover=message=>{running=false;button.hidden=false;button.disabled=false;status.textContent=message;status.removeAttribute('aria-busy');};
    async function verify() {
      if(running||!form.isConnected)return;
      running=true;attempts++;button.hidden=true;button.disabled=true;status.setAttribute('aria-busy','true');
      const controller=new AbortController();paymentAbort=controller;
      const timeout=setTimeout(()=>controller.abort(),30000);
      try {
        const response=await fetch(form.action,{method:'POST',body:new FormData(form),credentials:'same-origin',cache:'no-store',headers:{'Accept':'application/json'},signal:controller.signal});
        if(!response.ok||!response.headers.get('Content-Type')?.includes('application/json'))throw new Error('No se pudo consultar el pago. Puedes reintentar o ver tu reserva.');
        const data=await response.json();if(!form.isConnected)return;
        if(!data.pendiente){const url=new URL(data.url,location.origin);if(url.origin!==location.origin)throw new Error('No se pudo abrir la reserva.');if(window.thirdCutNavigate)window.thirdCutNavigate(url.href);else location.replace(url.href);return;}
        running=false;
        if(attempts<3){status.textContent='PayPal todavía está procesando el pago. Volveremos a consultar en unos segundos.';paymentTimer=setTimeout(verify,3000);}
        else recover('El pago sigue pendiente de confirmación. Puedes reintentar o consultar el estado de tu reserva. No pagues otra vez.');
      } catch(error) {if(form.isConnected)recover('No se pudo consultar el pago. Puedes reintentar o ver tu reserva.');}
      finally {clearTimeout(timeout);}
    }
    form.addEventListener('submit',e=>{e.preventDefault();attempts=0;verify();});
    verify();
  }
  function configurarDisponibilidad(form) {
    if (form.dataset.optionsReady) return;
    form.dataset.optionsReady='1';
    const barberos=JSON.parse(document.getElementById('opciones-barberos').textContent);
    const servicios=JSON.parse(document.getElementById('opciones-servicios').textContent);
    const servicio=form.elements.servicio,barbero=form.elements.barbero,estilo=form.elements.estilo;
    const ayuda=document.getElementById('estilo-ayuda');
    form.actualizarSelecciones=()=>{
      const anterior=barbero.value;
      barbero.replaceChildren(new Option(form.hasAttribute('data-waitlist')?'Cualquier barbero compatible':'Selecciona un barbero',''));
      barberos.filter(p=>!servicio.value||p.servicios.includes(Number(servicio.value))).forEach(p=>{
        barbero.add(new Option(p.nombre,p.id,false,String(p.id)===anterior));
      });
      const elegido=servicios.find(s=>String(s.id)===servicio.value);
      if(estilo&&ayuda){
        estilo.disabled=!elegido?.admite_estilo;
        if(elegido&&!elegido.admite_estilo)estilo.value='';
        ayuda.textContent=!elegido?'Selecciona primero un servicio.':estilo.disabled?'Este servicio no necesita una referencia de corte.':'';
        ayuda.hidden=!ayuda.textContent;
      }
    };
    servicio.addEventListener('change',form.actualizarSelecciones);
    form.actualizarSelecciones();
  }
  function configurarAcceso() {
    const dialog=document.getElementById('reserva-acceso');
    if(!dialog||dialog.dataset.ready)return;
    dialog.dataset.ready='1';
    let origen=null;
    document.querySelectorAll('[data-auth-required]').forEach(a=>a.addEventListener('click',e=>{
      if(e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||typeof dialog.showModal!=='function')return;
      e.preventDefault();origen=a;
      const login=dialog.querySelector('[data-login]'),registro=dialog.querySelector('[data-register]');
      [login,registro].forEach(link=>{const url=new URL(link.href,location.origin);url.searchParams.set('next',a.dataset.resumen);link.href=url.href;});
      dialog.showModal();login.focus();
    }));
    dialog.querySelectorAll('[data-close-dialog]').forEach(b=>b.addEventListener('click',()=>dialog.close()));
    dialog.addEventListener('click',e=>{if(e.target===dialog){const rect=dialog.getBoundingClientRect();if(e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom)dialog.close();}});
    dialog.addEventListener('keydown',e=>{
      if(e.key!=='Tab')return;
      const controles=Array.from(dialog.querySelectorAll('a[href],button:not(:disabled),[tabindex="0"]')).filter(el=>el.getClientRects().length);
      const primero=controles[0],ultimo=controles[controles.length-1];
      if(e.shiftKey&&document.activeElement===primero){e.preventDefault();ultimo.focus();}
      else if(!e.shiftKey&&document.activeElement===ultimo){e.preventDefault();primero.focus();}
    });
    dialog.addEventListener('close',()=>origen?.focus());
  }
  window.thirdCutPageInit=()=>{
    document.querySelectorAll('[data-agenda-filters]').forEach(form=>{
      if(form.dataset.ready)return;form.dataset.ready='1';
      const radios=form.querySelectorAll('[name=periodo]'),desde=form.elements.desde,hasta=form.elements.hasta;
      const actualizar=()=>{const valor=form.querySelector('[name=periodo]:checked')?.value;[desde,hasta].forEach(f=>{if(f)f.disabled=valor!=='personalizado';});};
      radios.forEach(r=>r.addEventListener('change',actualizar));actualizar();
    });
    configurarAcceso();
    configurarPago();
    const progress=document.querySelector('.booking-progress');
    const mark=step=>{if(progress)progress.querySelectorAll('li').forEach(li=>{if(Number(li.dataset.stage)===step)li.setAttribute('aria-current','step');else li.removeAttribute('aria-current');});};
    if(progress)mark(Number(progress.dataset.current));
    const service=document.querySelector('#id_servicio'),barber=document.querySelector('#id_barbero'),date=document.querySelector('#id_fecha');
    if(service&&barber&&date&&(service.closest('form').hasAttribute('data-waitlist')||service.closest('form').hasAttribute('data-admin-availability')))configurarDisponibilidad(service.closest('form'));
    if(service&&barber&&date&&service.closest('form').hasAttribute('data-booking-wizard')){
      const form=service.closest('form');
      configurarDisponibilidad(form);
      if(!form.dataset.wizardReady){
        form.dataset.wizardReady='1';
        const fields=['servicio','estilo','cupon','barbero','fecha'].map(n=>document.querySelector('#id_'+n)).filter(Boolean);
        const key='thirdcut.reserva.'+(document.querySelector('#content-shell')?.dataset.user||'anon');
        if(!fields.some(f=>new URLSearchParams(location.search).has(f.name))){
          try{const saved=JSON.parse(sessionStorage.getItem(key)||'{}');fields.forEach(f=>{if(!new URLSearchParams(location.search).has(f.name)&&saved[f.name]!==undefined){f.value=saved[f.name];if(f===service)f.dispatchEvent(new Event('change'));}});}catch{}
        }
        form.actualizarSelecciones();
        const save=()=>{try{sessionStorage.setItem(key,JSON.stringify(Object.fromEntries(fields.map(f=>[f.name,f.value]))));}catch{}};
        fields.forEach(f=>f.addEventListener('change',save));form.addEventListener('submit',save);
        const submit=form.querySelector('button:not([type]),button[type="submit"]');
        const controls=document.createElement('div');controls.className='wizard-controls';
        const next=document.createElement('button');next.type='button';next.textContent='Continuar';
        const back=document.createElement('button');back.type='button';back.textContent='Volver al servicio';controls.append(next,back);form.append(controls);
        const errorServicio=fields.some(f=>['servicio','estilo','cupon'].includes(f.name)&&f.parentElement.querySelector('[role="alert"]'));
        let step=!errorServicio&&new URLSearchParams(location.search).has('fecha')?2:1;
        const render=backwards=>{if(progress)progress.dataset.current=String(step);mark(step);fields.forEach(f=>{const second=['barbero','fecha'].includes(f.name);f.parentElement.hidden=second?step===1:step===2;});submit.hidden=step===1;next.hidden=step===2;back.hidden=step===1;const grid=service.parentElement.parentElement;grid.classList.remove('wizard-fields');grid.toggleAttribute('data-back',backwards);void grid.offsetWidth;grid.classList.add('wizard-fields');};
        next.addEventListener('click',()=>{if(service.reportValidity()){save();step=2;render(false);barber.focus();}});
        back.addEventListener('click',()=>{step=1;render(true);service.focus();});
        form.addEventListener('keydown',e=>{if(e.key==='Enter'&&step===1){e.preventDefault();next.click();}});
        render(false);
      }
    }

    intervals.forEach(clearInterval);intervals=[];
    document.querySelectorAll('form[data-sending]').forEach(f=>{delete f.dataset.sending;f.querySelectorAll('[aria-busy]').forEach(b=>{b.disabled=false;b.removeAttribute('aria-busy');});});
    document.querySelectorAll('[data-expira]').forEach(el=>{
      const fin=Date.parse(el.dataset.expira);if(!Number.isFinite(fin))return;
      const tick=()=>{const s=Math.max(0,Math.ceil((fin-Date.now())/1000));el.textContent=s?`Tiempo restante: ${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`:'El plazo de pago venció. Actualiza el estado de tu reserva.';};tick();intervals.push(setInterval(tick,1000));
    });
  };
  document.addEventListener('click',e=>{const b=e.target.closest('[data-dismiss]');if(b)b.closest('.notice').remove();});
  window.thirdCutPageInit();
  const audio=document.querySelector('#ambiente');if(!audio)return;
  const disco=document.querySelector('#vinyl'),panel=document.querySelector('#music-panel'),toggle=document.querySelector('#music-toggle'),mute=document.querySelector('#music-mute'),volume=document.querySelector('#music-volume'),status=document.querySelector('#music-status');
  let prefs={volume:.2,muted:false,playing:true,time:0};
  try{const saved=JSON.parse(localStorage.getItem('thirdcut.audio')||'null');if(saved&&typeof saved==='object')prefs={...prefs,...saved};}catch{}
  audio.volume=Number.isFinite(Number(prefs.volume))?Math.max(0,Math.min(1,Number(prefs.volume))):.2;audio.muted=prefs.muted===true;volume.value=audio.volume;
  const save=()=>{try{localStorage.setItem('thirdcut.audio',JSON.stringify({volume:audio.volume,muted:audio.muted,playing:prefs.playing,time:audio.currentTime}));}catch{}};
  const refresh=()=>{disco.classList.toggle('playing',!audio.paused);toggle.textContent=audio.paused?'Reproducir':'Pausar';mute.textContent=audio.muted?'Activar sonido':'Silenciar';status.textContent=audio.paused?'Música pausada':audio.muted?'Reproduciendo sin sonido':'Reproduciendo';};
  disco.addEventListener('click',()=>{panel.hidden=!panel.hidden;disco.setAttribute('aria-expanded',String(!panel.hidden));});
  document.querySelector('#music-close').addEventListener('click',()=>{panel.hidden=true;disco.setAttribute('aria-expanded','false');disco.focus();});
  toggle.addEventListener('click',async()=>{prefs.playing=audio.paused;if(audio.paused){try{await audio.play();}catch{status.textContent='No se pudo reproducir el archivo de música.';}}else audio.pause();save();refresh();});
  mute.addEventListener('click',()=>{audio.muted=!audio.muted;refresh();save();});volume.addEventListener('input',()=>{audio.volume=Number(volume.value);save();});
  audio.addEventListener('loadedmetadata',()=>{if(Number.isFinite(prefs.time)&&prefs.time>0&&Number.isFinite(audio.duration))audio.currentTime=prefs.time%audio.duration;});
  audio.addEventListener('play',refresh);audio.addEventListener('pause',refresh);audio.addEventListener('error',()=>{status.textContent='La música no está disponible.';toggle.disabled=true;});
  addEventListener('pagehide',save);setInterval(save,3000);refresh();
  if(prefs.playing===true){audio.play().catch(()=>{status.textContent='Pulsa reproducir para escuchar música.';});}
})();
