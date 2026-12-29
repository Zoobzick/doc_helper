const $=s=>document.querySelector(s),page=document.body.dataset.page,params=new URLSearchParams(location.search)
const paths=['M3 10L12 3L21 10V21H14V14H10V21H3Z','M3 4H21V20H3ZM3 9H21M9 9V20M3 14H21','M5 3H15L20 8V21H5ZM9 12H16M9 16H16','M3 5H10L12 8H21V20H3Z']
function icon(i){return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="'+paths[i]+'"/></svg>'}
document.body.insertAdjacentHTML('afterbegin',`<aside id="rail"><div class="brand"><b class="logo">DH</b>Doc Helper</div><nav><small>РАБОЧАЯ ОБЛАСТЬ</small>${['index','registry','act','picker'].map((n,i)=>'<a href="'+n+'.html" '+(n===page?'aria-current="page"':'')+'>'+icon(i)+['Рабочий стол','Паспорта','Создать АОСР','Выбор паспортов'][i]+'</a>').join('')}</nav></aside>
<main><header><button class="plain" id="toggle" aria-expanded="true" aria-controls="rail" aria-label="Меню">☰</button><span>ПТО &nbsp; / &nbsp; Корпус 04</span><small class="push">Демо · без отправки</small><b>А. Волков</b></header><div class="wrap"></div></main>`)
$('#toggle').onclick=e=>e.target.setAttribute('aria-expanded',!document.body.classList.toggle('closed'))
const root=$('.wrap'),docs=Array.from({length:320},(_,i)=>({id:'КП-'+(4320-i),name:['Бетон В25 F150 W6','Арматура А500С Ø16','Прокат листовой 09Г2С','Проволока Вр-1 Ø5','Щебень фр. 5–20','Сетка сварная 100×100','Цемент ЦЕМ I 42,5Н'][i%7],date:String(28-Math.floor(i/12)).padStart(2,'0')+'.10.2026',flag:i%10===1,sheets:i%3+1}))
const tag=d=>d.flag?'<span class="tag warn">Уточнить</span>':'<span class="tag">Проверен</span>'
const get=k=>{try{return JSON.parse(localStorage.getItem('dh-audit-'+k))}catch{return null}}
const put=(k,v)=>{try{localStorage.setItem('dh-audit-'+k,JSON.stringify(v));return true}catch{return false}}
if(page==='index'){
root.innerHTML=`<div class="bar"><div><h1>Рабочий стол</h1><p>Среда, 28 октября 2026 · Инженер ПТО</p></div><a class="btn primary" href="act.html?new">＋ Создать акт</a></div>
<div class="cards"><article><a href="act.html">Незавершённый акт<strong>АОСР-118</strong><p>Продолжить заполнение →</p></a></article><article><a href="registry.html?review">Паспорта к уточнению<strong>32</strong><p>Открыть очередь →</p></a></article><article><a href="registry.html">Паспорта качества<strong>320</strong><p>Перейти в реестр →</p></a></article></div>
<div class="grid"><section><div class="bar"><h2>Последние документы</h2><a href="registry.html">Все паспорта →</a></div><div class="item"><div><a href="act.html">АОСР-118 · Армирование плиты</a><p>КЖ-39 · оси 1–4 / А–Г</p></div><span class="tag draft">Черновик</span></div>${docs.slice(0,5).map(d=>'<div class="item"><a href="registry.html?q='+encodeURIComponent(d.id)+'">'+d.id+' · '+d.name+'</a>'+tag(d)+'</div>').join('')}</section>
<section><div class="bar"><h2>Быстрый доступ</h2></div><div class="item"><a href="act.html?project">Новый акт по КЖ-39 →</a></div><div class="item"><a href="picker.html">Подобрать паспорта к акту →</a></div><details><summary>Как проверить паспорт?</summary><p>Сверьте номер, материал и дату с оригиналом. В акте проверьте число листов.</p></details><details><summary>Как искать документы?</summary><p>В реестре нажмите / и введите номер или часть названия материала. Строки можно отмечать на разных страницах.</p></details></section></div>`
}
function registry(box,pick,initial=[]){
let selected=new Set(initial),offset=0,reverse=false,only=false
box.innerHTML=`<div class="row" style="margin-bottom:14px"><input type="search" aria-label="Поиск паспортов" placeholder="Номер или материал   /" id="q"><label><input id="review" type="checkbox"> Уточнить (32)</label><label><input type="checkbox" id="only"> Выбранные</label><button id="reset" type="button" class="plain">Сбросить</button></div>
<div class="scroll" tabindex="0" role="region" aria-label="Паспорта"><table><thead><tr><th><input type="checkbox" id="all" aria-label="Выбрать страницу"></th><th aria-sort="descending"><button class="plain" id="sort">Номер ↓</button></th><th>Материал</th><th>Дата</th><th>Листы</th><th>Статус</th></tr></thead><tbody></tbody></table></div>
<footer><span role="status" id="count"></span><div class="row"><button id="prev" aria-label="Назад">←</button><button id="next" aria-label="Далее">→</button></div><button id="use" class="primary"></button></footer>`
const find=s=>box.querySelector(s),q=find('#q'),review=find('#review'),all=find('#all'),list=find('tbody'),use=find('#use')
if(!pick){q.value=params.get('q')||'';review.checked=params.has('review')}
function draw(reset=false){
if(reset){offset=0;find('.scroll').scrollTop=0}
only=find('#only').checked
let filtered=docs.filter(d=>(!only||selected.has(d.id))&&(!review.checked||d.flag)&&(d.id+' '+d.name).toLowerCase().includes(q.value.toLowerCase().trim()))
if(reverse)filtered.reverse()
if(offset>=filtered.length)offset=Math.max(0,offset-20)
let rows=filtered.slice(offset,offset+20)
list.innerHTML=rows.map(d=>`<tr><td><input aria-label="Паспорт ${d.id}" type="checkbox" value="${d.id}" ${selected.has(d.id)?'checked':''}></td><td><b>${d.id}</b></td><td>${d.name}</td><td>${d.date}</td><td>${d.sheets}</td><td>${tag(d)}</td></tr>`).join('')||'<tr><td colspan="6">Нет совпадений. Сбросьте фильтры.</td></tr>'
function count(){
let n=rows.filter(d=>selected.has(d.id)).length
all.checked=!!n&&n===rows.length;all.indeterminate=!!n&&!all.checked;all.disabled=!rows.length
find('#count').textContent=(rows.length?offset+1:0)+'–'+(offset+rows.length)+' из '+filtered.length+' · Выбрано '+selected.size
use.textContent=(pick?'Применить':'В новый акт')+' ('+selected.size+')';use.disabled=!pick&&!selected.size
}
count()
all.onchange=()=>{rows.forEach(d=>all.checked?selected.add(d.id):selected.delete(d.id));draw()}
list.onchange=e=>{let c=e.target;c.checked?selected.add(c.value):selected.delete(c.value);only?draw():count()}
find('#prev').disabled=!offset;find('#next').disabled=offset+20>=filtered.length
}
find('#sort').onclick=e=>{reverse=!reverse;e.target.textContent='Номер '+(reverse?'↑':'↓');e.target.parentElement.setAttribute('aria-sort',reverse?'ascending':'descending');draw(true)}
find('#prev').onclick=()=>{offset-=20;draw();find('.scroll').scrollTop=0}
find('#next').onclick=()=>{offset+=20;draw();find('.scroll').scrollTop=0}
find('#reset').onclick=()=>{q.value='';review.checked=find('#only').checked=false;draw(true);q.focus()}
q.oninput=review.onchange=find('#only').onchange=()=>draw(true)
use.onclick=()=>pick?pick([...selected]):location.assign('act.html?new&ids='+encodeURIComponent([...selected].join(',')))
document.onkeydown=e=>{if(e.key==='/'&&!/INPUT|TEXTAREA/.test(e.target.tagName)&&box.getClientRects().length){e.preventDefault();q.focus()}}
draw()
}
if(page==='registry'){
root.innerHTML='<div class="bar"><div><h1>Паспорта качества</h1><p>320 документов · Отметьте паспорта для нового акта</p></div><a class="btn" href="act.html">Открыть черновик</a></div><section></section>'
registry($('section'))
}
if(['act','picker'].includes(page)){
const fresh=params.has('new')||params.has('project'),key=fresh?'new':'draft'
const saved=get(key),seed=params.get('ids'),base=seed&&saved?.seed!==seed?null:saved
let ids=base?.ids||(seed?seed.split(',').filter(id=>docs.some(d=>d.id===id)):fresh?[]:['КП-4320'])
root.innerHTML=`<div class="bar"><div><h1>Акт скрытых работ</h1><p>Корпус 04 · <span id="save">Демонстрационный черновик</span></p></div><a href="registry.html">К паспортам →</a></div>
<div class="grid"><form id="act"><section><div class="bar"><h2>01 &nbsp; Основные сведения</h2><span class="tag draft">Черновик</span></div>
<div class="form"><label>Шифр проекта<select name="project" required><option>КЖ-39</option><option>КМ-12</option></select></label><label>Номер акта<input required name="num" placeholder="АОСР-119"></label><label>Дата акта<input type="date" required name="date" value="2026-10-28"></label>
<label class="wide">Выполненные работы<textarea required name="work" rows="2" placeholder="Укажите конструкцию и оси"></textarea></label>
<label>Начало работ<input type="date" name="start" required value="2026-10-26"></label><label>Окончание работ<input type="date" name="end" required value="2026-10-27"></label><label>Экземпляры<input type="number" min="1" name="copies" required value="3"></label></div>
<label>Подписант подрядчика &nbsp; <select name="person"><option>Иванов И. П. · приказ № 45</option><option>Петров В. А. · приказ № 61</option></select></label></section>
<section><div class="bar"><h2>02 &nbsp; Паспорта материалов</h2><button id="open" type="button">＋ Выбрать паспорта</button></div><div id="chosen"></div></section></form>
<section class="summary"><h2>Проверка акта</h2><div id="stats"></div><p id="status" role="status"></p><button class="primary" form="act">Проверить поля</button><button id="store">Сохранить на устройстве</button><p><small>Только для вымышленных данных. Один черновик на режим. Новый подбор из реестра заменит локальный новый акт при изменении.</small></p></section></div>
<dialog aria-labelledby="heading"><div class="bar"><h2 id="heading">Паспорта материалов</h2><button id="cancel">Отмена</button></div><div id="pick"></div></dialog>`
const f=$('#act'),modal=$('dialog'),statusEl=$('#status')
for(const [k,v] of Object.entries(base?.fields||(fresh?{}:{num:'АОСР-118',work:'Армирование фундаментной плиты в осях 1–4 / А–Г'})))f.elements.namedItem(k).value=v
function save(){
$('#save').textContent=put(key,{seed,ids,fields:Object.fromEntries(new FormData(f))})?'Сохранено локально · '+new Date().toLocaleTimeString('ru'):'Хранилище недоступно'
statusEl.textContent='';f.elements.end.setCustomValidity('')
}
function show(){
let items=docs.filter(d=>ids.includes(d.id))
$('#chosen').innerHTML=items.map(d=>'<div class="item"><div><b>'+d.id+'</b> · '+d.name+'<p>'+d.date+' · '+d.sheets+' л.</p></div>'+tag(d)+'<button type="button" class="plain" data-id="'+d.id+'" aria-label="Убрать '+d.id+'">Убрать</button></div>').join('')||'<p>Паспорта не добавлены. Выберите документы из реестра.</p>'
$('#stats').innerHTML='<p>Паспортов · '+items.length+'</p><p>Листов · '+items.reduce((s,d)=>s+d.sheets,0)+'</p><p class="tag warn">Уточнить · '+items.filter(d=>d.flag).length+'</p>'
}
$('#chosen').onclick=e=>{if(e.target.dataset.id){ids=ids.filter(i=>i!==e.target.dataset.id);show();save();$('#open').focus()}}
$('#open').onclick=()=>{registry($('#pick'),v=>{ids=v;show();save();modal.close()},ids);modal.showModal();$('#q').focus()}
$('#cancel').onclick=()=>modal.close()
modal.onclose=()=>$('#open').focus()
f.oninput=save;$('#store').onclick=save
f.onsubmit=e=>{e.preventDefault();const {end,start,date}=f.elements
let issue=end.value<start.value?'Окончание раньше начала работ':end.value>date.value?'Окончание позже даты акта':''
end.setCustomValidity(issue);end.reportValidity();statusEl.className=issue?'error':'';statusEl.textContent=issue||'Обязательные поля и даты проверены. Отправки нет.'}
show()
if(page==='picker')$('#open').click()
}

