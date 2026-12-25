{
  const {audit} = details;
  const panel = node("article"); panel.id="queue-block";
  const totalReview=summary.graph_review_pairs;
  const head=node("div",null,"map-head");
  head.append(node("h2","Почему пары попали на проверку"),action("Все "+count(totalReview)+" пар →",()=>openPairs("graph")));
  const list=node("div",null,"rev-list");
  panel.append(head,node("p", "Модель предложила объединить "+count(audit.original_labels.same_branch)+" пар. Проверка адресов оставила "+count(decisions.same_branch)+", граф принял "+count(audit.links.same_branch)+"."),
    node("p","Доли рассчитаны от всей очереди. Нажмите на причину, чтобы посмотреть пары и исходные ответы."),list);
  for(const [id,n] of Object.entries(audit.review_causes)){
    const row=action("",()=>openPairs("cause_"+id),"rev-row");
    const track=node("span",null,"rev-track"),fill=node("i");
    fill.style.width=(100*n/totalReview)+"%";
    fill.style.background=["forbidden_pair","address_conflict"].includes(id)?"#008f83":"#8864ed";
    track.append(fill);row.append(node("span",audit.cause_titles[id]),track,node("b",count(n)),node("small",fraction(n,totalReview)));
    list.append(row);
  }
  panel.append(node("p","Первые три причины относятся к проверке адресов. Последние две возникают при объединении групп. В исходных ответах модели метку «Неопределённо» получили "+count(audit.original_labels.uncertain||0)+" пар."));
  byId("quality").before(panel);
  const section=byId("groups"), map=node("article");map.id="map-block";
  const heading=node("div",null,"map-head"),grid=node("div",null,"mini"),hint=node("div");
  hint.id="hover-card";const caption="Выберите группу для просмотра карточек и связей.";
  const query=section.querySelector("input"),filter=section.querySelector("select");
  let active;
  function reset(){
    if(active) active.setAttribute("aria-pressed","false");
    active=null;hint.textContent=caption;
  }
  query.addEventListener("input",reset);filter.addEventListener("change",reset);
  heading.append(node("h2","Граф подтверждённых связей"),action("Сбросить выбор",()=>{filter.value="";query.value="";query.dispatchEvent(new Event("input"));}));
  map.append(heading,node("p",audit.group_sizes[3]+" групп по три карточки и "+audit.group_sizes[2]+" групп по две. Одиночные карточки ("+count(summary.singletons)+") доступны в списке ниже."),grid,hint);
  section.prepend(map);reset();
  for(const group of details.components.filter(g=>g.card_ids.length>1).sort((a,b)=>b.card_ids.length-a.card_ids.length)){
    const ids=group.card_ids, pts=ids.length===2?[[5,11],[25,11]]:[[15,4],[5,18],[25,18]];
    const description=shortName(ids[0])+" · "+(cards.get(ids[0]).address||"Без адреса")+" · "+ids.length+" карточки";
    const cell=action("",()=>{
      filter.value="";query.value=group.component_id;query.dispatchEvent(new Event("input"));
      active=cell;cell.setAttribute("aria-pressed","true");hint.textContent=description;
      const entry=section.querySelector(".list details");if(entry){entry.open=true;entry.scrollIntoView({block:"center"});}
    },"cell");
    cell.title=description;cell.setAttribute("aria-label",description);cell.setAttribute("aria-pressed","false");
    cell.onmouseenter=cell.onfocus=()=>hint.textContent=description;
    cell.onmouseleave=cell.onblur=()=>hint.textContent=active?.title||caption;
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");svg.setAttribute("viewBox","0 0 30 22");
    function part(tag,attrs){const el=document.createElementNS(svg.namespaceURI,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);svg.append(el);}
    const color=ids.length===2?"#09988d":"#9269f1";
    for(const link of linksByGroup.get(group.component_id)||[]){
      const [x1,y1]=pts[ids.indexOf(link.left_id)],[x2,y2]=pts[ids.indexOf(link.right_id)];
      part("line",{x1,y1,x2,y2,stroke:color,"stroke-width":1.6});
    }
    for(const [cx,cy] of pts)part("circle",{cx,cy,r:3.3,fill:color});
    cell.append(svg);grid.append(cell);
  }
}
