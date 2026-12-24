/// <reference types="vite/client" />
import { createRecipeController, mountRecipeControls, mountRecipeView, validateRecipe, prepareCatalog } from '@kumo-hq/recipe-visualizer'
import type { Recipe } from '@kumo-hq/recipe-visualizer'
import css from '@kumo-hq/recipe-visualizer/style.css?inline'

const MAX_BYTES = 64 * 1024, MAX_ROWS = 100, MAX_EDGES = 1000, MAX_WIDGETS = 4
const slug = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const idPattern = /^[A-Za-z0-9_-]{1,100}$/
const widgetSelector = 'div[data-tayori-recipe],div[data-tayori-recipe-field]'
type Obj = Record<string, unknown>
type Input = { el: HTMLElement, recipe: Recipe, key: string, prs: string[] }
type Mounted = { key: string, dispose: () => void }
const mounted = new Map<HTMLElement, Mounted>()
let generation = 0, fingerprint = ''
const own = (x: unknown,k: string): x is Obj => !!x && typeof x === 'object' && Object.prototype.hasOwnProperty.call(x,k)
function path(value: unknown, field: string) {
  if (!/^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){1,7}$/.test(field)) return undefined
  return field.split('.').reduce<unknown>((x,k) => own(x,k) ? x[k] : undefined,value)
}
function cleanImage(config: unknown) {
  if (!config || typeof config !== 'object') return
  const image = config as Record<string,unknown>
  if (image.source === 'url') throw Error('Only Cooking Catalog, emoji or no artwork is supported')
  if (image.style !== undefined && (typeof image.style !== 'string' || !/^[A-Za-z0-9_-]{1,40}$/.test(image.style))) throw Error('Invalid catalog artwork style')
}
function checked(raw: unknown): Recipe {
  const serialized = typeof raw === 'string' ? raw : JSON.stringify(raw)
  if (typeof serialized !== 'string' || new TextEncoder().encode(serialized).length > MAX_BYTES) throw Error('Recipe exceeds 64 KiB or is unavailable')
  const parsed = JSON.parse(serialized)
  if (!parsed || typeof parsed !== 'object' || !Array.isArray(parsed.ingredients) || !Array.isArray(parsed.actions) || !parsed.ingredients.length || !parsed.actions.length || parsed.ingredients.length > MAX_ROWS || parsed.actions.length > MAX_ROWS) throw Error('Expected 1–100 ingredients and actions')
  let edges=0
  cleanImage(parsed.ingredientImages)
  for (const entry of [...parsed.ingredients, ...parsed.actions]) {
    if (!entry || typeof entry !== 'object' || typeof entry.id !== 'string' || !idPattern.test(entry.id)) throw Error('Invalid recipe item ID')
    cleanImage(entry.image)
    if (entry.catalogId !== undefined && (typeof entry.catalogId !== 'string' || !slug.test(entry.catalogId) || entry.catalogId.length > 100)) throw Error('Invalid catalog ID')
    for (const key of ['after','uses','techniques']) if (entry[key] !== undefined) {
      if (!Array.isArray(entry[key]) || !entry[key].every((value:unknown)=>typeof value === 'string' && idPattern.test(value))) throw Error('Invalid recipe connections')
      edges += entry[key].length
    }
    if (entry.techniques?.some((value:string)=>!slug.test(value))) throw Error('Invalid technique ID')
  }
  if (edges > MAX_EDGES) throw Error('Recipe has too many connections')
  return validateRecipe(parsed,{requireAllIngredients:true})
}
function status(el:HTMLElement, message:string) {
  mounted.get(el)?.dispose(); mounted.delete(el)
  const shadow=el.shadowRoot ?? el.attachShadow({mode:'open'})
  const p=document.createElement('p');p.setAttribute('role','status');p.textContent=message
  shadow.replaceChildren(p)
}
function mount(input:Input) {
  const {el,recipe,key}=input
  mounted.get(el)?.dispose()
  const shadow=el.shadowRoot ?? el.attachShadow({mode:'open'})
  const style=document.createElement('style')
  style.textContent=css+'\n:host{display:block;min-width:0;font:14px/1.5 system-ui;color:#172554}.tray{padding:12px;background:white;border:1px solid #cbd5e1;border-radius:12px;min-width:0;overflow:hidden}.controls{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-end;margin:0 0 12px}.visual{min-width:0;max-width:100%;overflow:auto}.visual .recipe-table th{min-width:76px;white-space:nowrap}.visual .recipe-table th:first-child{min-width:155px}.title{margin:0 0 12px;font-size:20px}button,select{font:inherit;color:inherit}button{cursor:pointer}[hidden]{display:none!important}'
  const tray=document.createElement('section');tray.className='tray'
  const heading=document.createElement('h2');heading.className='title';heading.textContent=recipe.title
  const controls=document.createElement('div');controls.className='controls'
  const visual=document.createElement('div');visual.className='visual'
  tray.append(heading,controls,visual);shadow.replaceChildren(style,tray)
  const controller=createRecipeController(recipe,{view:'table',interaction:'hover-pin',controls:{viewSwitcher:true,displaySettings:true,servingControl:true,iconSwitcher:true}})
  const disposeControls=mountRecipeControls(controls,controller)
  const disposeView=mountRecipeView(visual,controller,{loadCatalog:false})
  mounted.set(el,{key,dispose:()=>{disposeView();disposeControls();shadow.replaceChildren()}})
}

async function sync(values:unknown) {
  for (const [el,entry] of mounted) if (!el.isConnected) {entry.dispose();mounted.delete(el)}
  const hosts=[...document.querySelectorAll<HTMLElement>(widgetSelector)].filter(e=>!e.closest('template'))
  const inputs:Input[]=[]
  for (const [index,el] of hosts.entries()) {
    if (index>=MAX_WIDGETS) {status(el,'Recipe widget limit reached');continue}
    try {
      const field=el.getAttribute('data-tayori-recipe-field')
      // A live binding never falls back to inline data if consent is revoked.
      const recipe=checked(field ? path(values,field):el.getAttribute('data-tayori-recipe'))
      const prs=(el.getAttribute('data-tayori-recipe-pr')??'').split(',').filter(Boolean)
      if (prs.length>5 || prs.some(p=>!/^\d{1,8}$/.test(p)||Number(p)<1)) throw Error('Invalid Cooking Catalog PR')
      const key=JSON.stringify([recipe,prs])
      inputs.push({el,recipe,key,prs})
    } catch(error) {status(el,'Recipe unavailable: '+(error instanceof Error?error.message:'invalid recipe'))}
  }
  const next=JSON.stringify(inputs.map(x=>x.key))
  // Periodic state checks do not reset the active display mode or pinned sidebar.
  if(next===fingerprint && inputs.every(x=>mounted.get(x.el)?.key===x.key)) return
  if(next===fingerprint && inputs.every(x=>mounted.get(x.el)?.key===x.key || x.el.shadowRoot?.textContent==='Loading recipe…'))return
  fingerprint=next
  const token=++generation
  for(const input of inputs) if(mounted.get(input.el)?.key!==input.key)status(input.el,'Loading recipe…')
  const prs=[...new Set(inputs.flatMap(x=>x.prs))].slice(0,5)
  if(inputs.length) {
    // The pinned library only accesses the fixed public Cooking Catalog paths.
    // Prepare the combined catalog once so multiple recipes do not overwrite it.
    const catalogRecipe={...inputs[0].recipe,ingredients:inputs.flatMap(x=>x.recipe.ingredients),actions:inputs.flatMap(x=>x.recipe.actions)}
    try {await prepareCatalog(catalogRecipe,prs.join(',')||undefined)} catch {/* text rendering survives a missing catalog */}
  }
  if(token!==generation)return
  for(const input of inputs) if(input.el.isConnected && mounted.get(input.el)?.key!==input.key) {
    try {mount(input)} catch {status(input.el,'Unable to render recipe')}
  }
}
;(window as Window & {tayoriRecipeSync?:(values:unknown)=>Promise<void>}).tayoriRecipeSync=sync
