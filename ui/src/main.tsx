import * as Select from '@radix-ui/react-select';
import {Check,ChevronDown} from 'lucide-react';
import React,{useRef,useEffect,useState} from 'react';import {createRoot} from 'react-dom/client';import {AnimatedBeam} from '@/components/ui/animated-beam';import {AnimatedThemeToggler} from '@/components/ui/animated-theme-toggler';import {Bot} from 'lucide-react';import {animate,useReducedMotion} from 'motion/react';import './style.css';import {marked} from 'marked';import DOMPurify from 'dompurify';
type Agent={provider?:string;name:string;active:boolean;busy:boolean};
// Brand artwork from LobeHub Icons (MIT), bundled locally by Vite.
import chatgptLogo from '@lobehub/icons-static-svg/icons/openai.svg?url';
import geminiLogo from '@lobehub/icons-static-svg/icons/gemini-color.svg?url';
import claudeLogo from '@lobehub/icons-static-svg/icons/claude-color.svg?url';
import grokLogo from '@lobehub/icons-static-svg/icons/grok.svg?url';
import museLogo from '@lobehub/icons-static-svg/icons/muse-color.svg?url';
import copilotLogo from '@lobehub/icons-static-svg/icons/copilot-color.svg?url';
import perplexityLogo from '@lobehub/icons-static-svg/icons/perplexity-color.svg?url';
import deepseekLogo from '@lobehub/icons-static-svg/icons/deepseek-color.svg?url';
import mistralLogo from '@lobehub/icons-static-svg/icons/mistral-color.svg?url';
const providerLogos:Record<string,string>={chatgpt:chatgptLogo,gemini:geminiLogo,claude:claudeLogo,grok:grokLogo,muse:museLogo,copilot:copilotLogo,perplexity:perplexityLogo,deepseek:deepseekLogo,mistral:mistralLogo};
function Avatar({provider='other'}:{provider?:string}){
 const logo=providerLogos[provider];
 if(!logo)return <Bot className="provider-logo" aria-hidden="true"/>;
 if(provider==='chatgpt'||provider==='grok')return <span className="provider-logo provider-logo-mono" style={{maskImage:`url("${logo}")`}} aria-hidden="true"/>;
 return <img className="provider-logo" src={logo} alt="" draggable={false}/>;
}
function Network({agents}:{agents:Agent[]}){
 const container=useRef<HTMLDivElement>(null),core=useRef<HTMLDivElement>(null);
 const refs=React.useMemo(()=>agents.map(()=>React.createRef<HTMLDivElement>()),[agents]);
 const reduced=useReducedMotion();const [ready,setReady]=useState(false);useEffect(()=>{const frame=requestAnimationFrame(()=>setReady(true));return()=>cancelAnimationFrame(frame)},[]);
 return <div ref={container} className="tayori-network" style={{position:"relative",display:"flex",width:"100%",alignItems:"center",justifyContent:"center",padding:40,minHeight:300,isolation:"isolate"}}>
 <div className="flex w-full max-w-lg items-center justify-between gap-10">
 {[0,1,2].map(col=><div key={col} className="flex flex-col items-center justify-center gap-10">{col===1?<div ref={core} className="beam-node beam-core"><img src="/ui-assets/tayori.svg" alt="Tayori" width={42} height={42}/><span className="beam-label absolute top-full mt-2">Tayori</span></div>:agents.map((a,i)=>i%2===(col===0?0:1)?<div key={a.name} className="relative"><div ref={refs[i]} className="beam-node"><Avatar provider={a.provider}/></div><span className="beam-label absolute top-full left-1/2 -translate-x-1/2 mt-1 whitespace-nowrap">{a.name}</span></div>:null)}</div>)}
 </div>
 {ready&&agents.map((a,i)=><AnimatedBeam key={a.name} containerRef={container} fromRef={refs[i]} toRef={core} curvature={Math.max(-90,Math.min(90,(Math.floor(i/2)-(Math.ceil((agents.length-i%2)/2)-1)/2)*100))} endYOffset={Math.max(-16,Math.min(16,(Math.floor(i/2)-(Math.ceil((agents.length-i%2)/2)-1)/2)*18))} reverse={i%2===1} pathColor="#91bce9" pathWidth={2} pathOpacity={a.active?1:.6} gradientStartColor="#5b9df5" gradientStopColor="#d0f4ff" duration={4} className={a.busy?(reduced?"tayori-link quiet-link":"tayori-link"):"tayori-link idle-link"}/>)}
 </div>
}
function Theme(){useEffect(()=>{const root=document.documentElement;const sync=()=>{root.dataset.theme=root.classList.contains('dark')?'dark':'light';try{localStorage.setItem('tayori-theme',root.dataset.theme)}catch{}};const observer=new MutationObserver(sync);observer.observe(root,{attributes:true,attributeFilter:['class']});return()=>observer.disconnect()},[]);return <AnimatedThemeToggler className="theme-button" aria-label="Toggle appearance"/>}
document.querySelectorAll<HTMLElement>('.provider-avatar').forEach(el=>createRoot(el).render(<Avatar provider={el.dataset.provider}/>));document.querySelectorAll<HTMLElement>('[data-markdown]').forEach(el=>{el.innerHTML=DOMPurify.sanitize(marked.parse(el.dataset.markdown||'',{async:false}) as string,{USE_PROFILES:{html:true},FORBID_TAGS:['img','form','input','button','style','iframe'],FORBID_ATTR:['style']})});const root=document.documentElement;root.classList.toggle('dark',root.dataset.theme==='dark');document.querySelectorAll<HTMLElement>('[data-network]').forEach(el=>createRoot(el).render(<Network agents={JSON.parse(el.dataset.network||'[]')}/>));document.querySelectorAll<HTMLElement>('.theme-slot').forEach(el=>createRoot(el).render(<Theme/>));window.addEventListener('tayori:enter',((ev:CustomEvent)=>{animate(ev.detail,{opacity:[0,1],y:[4,0]},{duration:matchMedia('(prefers-reduced-motion: reduce)').matches?0:.2})}) as EventListener);
function ProviderSelect({native}:{native:HTMLSelectElement}){const [value,setValue]=useState(native.value);const options=Array.from(native.options);return <Select.Root value={value} onValueChange={v=>{native.value=v;setValue(v);native.dispatchEvent(new Event('change',{bubbles:true}))}}><Select.Trigger className="provider-trigger" aria-label="AI provider"><span className="provider-choice"><Avatar provider={value}/><Select.Value/></span><Select.Icon><ChevronDown size={16}/></Select.Icon></Select.Trigger><Select.Portal><Select.Content className="provider-menu" position="popper" sideOffset={6} collisionPadding={12}><Select.Viewport>{options.map(o=><Select.Item className="provider-option" key={o.value} value={o.value}><Avatar provider={o.value}/><Select.ItemText>{o.text}</Select.ItemText><Select.ItemIndicator className="provider-check"><Check size={16}/></Select.ItemIndicator></Select.Item>)}</Select.Viewport></Select.Content></Select.Portal></Select.Root>}
document.querySelectorAll<HTMLSelectElement>('select[name="provider"]').forEach(native=>{const host=document.createElement('span');host.className='provider-select-host';native.after(host);createRoot(host).render(<ProviderSelect native={native}/>);native.hidden=true});
