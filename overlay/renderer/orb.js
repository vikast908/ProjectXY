// Orb window — a WebGL ambient "presence", driven by agent state. Voice + state only;
// it never shows text. Single-click = talk (instant), right-click = panel.
// Multiple switchable designs (set from the panel → core → 'orb' message).

const WS_URL = 'ws://127.0.0.1:8765';
const canvas = document.getElementById('orb');
const gl = canvas.getContext('webgl', { alpha: true, premultipliedAlpha: false, antialias: true });

const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }`;

// Shared GLSL header: uniforms + hue/noise helpers, prepended to every design.
// uSat desaturates ALL designs through hue2rgb (offline = true grey, not dim red).
const HEAD = `
precision highp float;
uniform vec2 iResolution; uniform float iTime; uniform float uHue; uniform float uIntensity;
uniform float uSat;
vec3 hue2rgb(float h){ h=h/360.0; vec3 k=vec3(3.0,2.0,1.0)/3.0;
  vec3 p=abs(fract(vec3(h)+k)*6.0-3.0); vec3 c=clamp(p-1.0,0.0,1.0);
  return mix(vec3(0.55), c, uSat); }
float hash(vec2 p){ return fract(sin(dot(p, vec2(41.3,289.1)))*43758.5453); }
float noise(vec2 p){ vec2 i=floor(p), f=fract(p);
  float a=hash(i), b=hash(i+vec2(1.0,0.0)), c=hash(i+vec2(0.0,1.0)), d=hash(i+vec2(1.0,1.0));
  vec2 u=f*f*(3.0-2.0*f); return mix(mix(a,b,u.x), mix(c,d,u.x), u.y); }
float fbm(vec2 p){ float v=0.0,a=0.5; for(int i=0;i<5;i++){ v+=a*noise(p); p*=2.0; a*=0.5; } return v; }
vec2 uvpos(){ return (gl_FragCoord.xy*2.0 - iResolution)/min(iResolution.x,iResolution.y); }
float dith(){ return (hash(gl_FragCoord.xy*0.7)-0.5)*0.012; }   // anti-banding on soft gradients
`;

// --- designs (each defines main()) ---------------------------------------
const SHADERS = {
  // organic turbulent nebula — two-tone depth + dithered glow
  plasma: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.3+0.7*uIntensity);
    // Cartesian swirl (NOT raw atan) — the angle jumps ±π on the left, and feeding
    // that into fbm drew a hard seam ray. Rotating uv keeps the motion, seamlessly.
    float ca=cos(t*0.3), sa=sin(t*0.3);
    vec2 ruv=mat2(ca,-sa,sa,ca)*uv;
    vec2 q=ruv*2.6 + vec2(0.0,-t*0.8);
    float n=fbm(q+fbm(q*1.7));
    float n2=fbm(ruv*1.8 - t*0.15);
    float body=smoothstep(0.98,0.30,r);
    float rim=smoothstep(0.72,0.98,r)*smoothstep(1.02,0.82,r);
    float glow=exp(-3.2*r); vec3 base=hue2rgb(uHue); vec3 tone=hue2rgb(uHue+35.0);
    vec3 col=mix(base,tone,n2)*(0.30+0.95*n)*body;
    col+=base*rim*(1.1+1.6*uIntensity);
    col+=base*glow*(0.12+0.45*uIntensity)*(1.0-body);
    col+=tone*uIntensity*0.5*smoothstep(0.55,0.0,r);
    float alpha=clamp(body+glow*0.30,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // liquid-glass: smooth flowing gradient bands with a glossy highlight
  aurora: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.12+0.5*uIntensity); vec2 p=uv*2.2;
    float w=sin(p.x*1.5+t + sin(p.y*1.7 - t*0.8)*1.3);
    w+=0.6*sin(r*6.0 - t*2.0 + uIntensity*3.0);
    float bands=0.5+0.5*sin(w*1.8 + noise(uv*3.0+t)*2.0);
    vec3 base=hue2rgb(uHue), c2=hue2rgb(uHue+45.0);
    float body=smoothstep(0.99,0.55,r);
    float spec=pow(max(0.0,1.0-length(uv-vec2(-0.33,0.34))),6.0);
    float spec2=pow(max(0.0,1.0-length(uv-vec2(0.28,-0.30))),8.0);      // second glint
    vec3 col=mix(base,c2,bands)*(0.45+0.7*bands)*body
             + vec3(1.0)*(spec*0.55+spec2*0.25)*body;
    float rim=smoothstep(0.75,0.98,r)*smoothstep(1.02,0.85,r);
    col+=base*rim*(0.8+1.2*uIntensity);
    float glow=exp(-3.0*r); col+=base*glow*(0.10+0.30*uIntensity)*(1.0-body);
    float alpha=clamp(body+glow*0.25,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // minimal luminous ring with a rotating bright arc, hollow center
  halo: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv); float a=atan(uv.y,uv.x);
    float t=iTime*(0.5+1.6*uIntensity);
    float radius=0.60+0.02*sin(iTime*1.3), thick=0.045+0.05*uIntensity;
    float ring=smoothstep(thick,0.0,abs(r-radius));
    float ring2=smoothstep(thick*0.55,0.0,abs(r-radius*0.70));           // inner counter-ring
    float arc=pow(0.5+0.5*cos(a - t*1.5),3.0);
    float arc2=pow(0.5+0.5*cos(a + t*2.3 + 1.5),2.0);
    vec3 base=hue2rgb(uHue); vec3 tone=hue2rgb(uHue+40.0);
    vec3 col=base*ring*(0.35+1.5*arc + 0.7*arc2*uIntensity);
    col+=tone*ring2*0.5*(0.4+arc2);
    float core=exp(-16.0*r)*(0.25+0.6*uIntensity); col+=base*core;
    float alpha=clamp(ring + ring2*0.5 + core + exp(-3.0*r)*0.12, 0.0, 1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // clean glass bubble with fake-3D shading + specular, gently breathing
  pulse: HEAD + `
  void main(){
    vec2 uv=uvpos();
    float breathe=0.02*sin(iTime*(1.1+2.0*uIntensity));
    float r=length(uv)/(0.80+breathe+0.05*uIntensity);
    vec3 base=hue2rgb(uHue+6.0*sin(iTime*0.7));    // slow living shimmer
    float body=smoothstep(1.0,0.0,r);
    float z=sqrt(max(0.0,1.0-r*r)); vec3 n=normalize(vec3(uv,z));
    float diff=clamp(dot(n, normalize(vec3(-0.5,0.6,0.7))),0.0,1.0);
    float spec=pow(diff,26.0);
    vec3 col=base*(0.22+0.8*diff)*body + vec3(1.0)*spec*0.7*body;
    float rim=smoothstep(0.55,1.0,r)*smoothstep(1.05,0.9,r);
    col+=base*rim*(1.0+1.5*uIntensity);
    float glow=exp(-3.2*r)*(0.10+0.4*uIntensity); col+=base*glow*(1.0-body);
    float alpha=clamp(body+glow*0.30,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.9))+dith(),alpha);
  }`,

  // orbiting particle sphere (golden-angle points on a rotating globe) + twinkle
  constellation: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    vec3 base=hue2rgb(uHue); vec3 tone=hue2rgb(uHue+45.0);
    float t=iTime*(0.3+1.1*uIntensity);
    vec3 col=vec3(0.0); float alpha=0.0;
    for(int i=0;i<30;i++){
      float fi=float(i);
      float y=1.0-(fi/29.0)*2.0; float rad=sqrt(max(0.0,1.0-y*y));
      float ang=fi*2.399963 + t*(1.0+0.3*sin(fi));
      vec3 pos=vec3(cos(ang)*rad, y, sin(ang)*rad);
      float ca=cos(t*0.4), sa=sin(t*0.4);
      pos.yz=mat2(ca,sa,-sa,ca)*pos.yz;
      float depth=0.5+0.5*pos.z;
      float tw=0.75+0.25*sin(iTime*(2.0+4.0*hash(vec2(fi,1.7)))+fi);   // twinkle
      float d=length(uv - pos.xy*0.60);
      float g=exp(-pow(d/(0.045+0.03*depth),2.0))*(0.4+0.9*depth)*tw;
      col+=mix(base,tone,depth)*g*(0.6+0.8*uIntensity); alpha+=g;
    }
    float glow=exp(-3.5*r)*(0.12+0.4*uIntensity); col+=base*glow; alpha+=glow*0.5;
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(), clamp(alpha,0.0,1.0));
  }`,

  // spiral galaxy — two log-spiral dust arms swirling into a bright core
  vortex: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv); float a=atan(uv.y,uv.x);
    float t=iTime*(0.25+0.75*uIntensity);
    float arm=a*2.0 - 6.0*log(r+0.35) + t*2.0;   // a*2.0 → 4π jump at the seam = sin-periodic, safe
    float sw=pow(0.5+0.5*sin(arm),2.0);
    // dust noise must be seamless: Cartesian coords, not raw angle (atan seam = left ray)
    float dust=fbm(uv*3.0 + vec2(t*0.4, -t*0.25));
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+50.0);
    float body=smoothstep(0.98,0.25,r);
    vec3 col=mix(base,tone,dust)*sw*(0.5+0.9*dust)*body*(0.7+0.8*uIntensity);
    float core=exp(-10.0*r)*(0.8+1.2*uIntensity); col+=mix(base,vec3(1.0),0.4)*core;
    float glow=exp(-3.0*r); col+=base*glow*(0.10+0.35*uIntensity)*(1.0-body);
    float alpha=clamp(body*max(sw*0.9,0.25)+core+glow*0.25,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // sonar ripples — standing rings + an emitting wavefront (great for listening)
  ripple: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.6+1.8*uIntensity);
    float w=sin(r*22.0 - t*3.0);
    float rings=pow(0.5+0.5*w,3.0)*exp(-2.2*r);
    float pulseR=fract(t*0.35);
    float front=smoothstep(0.06,0.0,abs(r-pulseR))*smoothstep(1.0,0.6,pulseR);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+30.0);
    float body=smoothstep(1.0,0.2,r);
    vec3 col=(base*rings*(0.7+1.1*uIntensity) + tone*front*1.4)*body;
    float core=exp(-9.0*r)*(0.5+0.8*uIntensity); col+=base*core;
    float alpha=clamp((rings+front)*body + core, 0.0, 1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // living flame — fbm-advected fire rising through the orb, white-hot core
  flame: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.8+1.4*uIntensity);
    float n=fbm(vec2(uv.x*2.4, uv.y*2.6 - t*2.0));
    float n2=fbm(vec2(uv.x*5.0+7.0, uv.y*5.0 - t*3.4));
    vec2 c=vec2(uv.x*(1.25+0.3*n2), uv.y*0.85+0.22 - 0.25*n);
    float f=clamp(1.0-length(c),0.0,1.0); f=pow(f,1.6)*(0.55+0.75*n);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+35.0);
    vec3 col=mix(base*0.9, vec3(1.0,0.97,0.9), pow(f,2.2))*f*(1.1+1.1*uIntensity);
    col+=tone*f*f*0.5;
    float body=smoothstep(1.0,0.35,r);
    col*=body;
    float glow=exp(-3.0*r)*0.2*(0.5+uIntensity); col+=base*glow;
    float alpha=clamp(f*body*1.4+glow,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.9))+dith(),alpha);
  }`,

  // faceted crystal — polar shards catching rotating light flashes
  crystal: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv); float a=atan(uv.y,uv.x);
    float t=iTime*(0.3+0.9*uIntensity);
    float seg=8.0;
    // wrap the angular cell index (mod seg) — otherwise the ±π seam splits one facet
    // into two different hash cells = a straight brightness line on the left
    float ci=mod(floor(a/6.2832*seg+0.5)+seg, seg);
    vec2 cell=vec2(ci, floor(r*5.0));
    float h=hash(cell);
    float flash=pow(0.5+0.5*sin(t*2.0+h*6.28),3.0);
    float ea=abs(fract(a/6.2832*seg+0.5)-0.5); float er=abs(fract(r*5.0)-0.5);
    float edge=smoothstep(0.5,0.42,max(ea,er));
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+55.0);
    float body=smoothstep(0.95,0.3,r);
    vec3 col=mix(base,tone,h)*(0.25+0.5*h+0.9*flash*(0.4+0.8*uIntensity))*edge*body;
    float rim=smoothstep(0.72,0.95,r)*smoothstep(1.0,0.85,r);
    col+=base*rim*(0.9+1.3*uIntensity);
    float core=exp(-8.0*r)*(0.3+0.5*uIntensity); col+=vec3(1.0)*core*0.6+base*core*0.4;
    float alpha=clamp(body*edge+rim+core,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // molten core — domain-warped churn with white-hot ridged veins (soft edge, no ring)
  molten: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.3+0.8*uIntensity);
    vec2 q=uv*2.0; q+=0.6*vec2(fbm(q+t*0.3), fbm(q.yx-t*0.25));
    float n=fbm(q*1.5);
    float veins=pow(1.0-abs(2.0*fbm(q*2.0+n)-1.0),3.0);
    vec3 base=hue2rgb(uHue), hot=mix(hue2rgb(uHue+30.0),vec3(1.0,0.95,0.85),0.6);
    float body=smoothstep(1.0,0.15,r);
    vec3 col=mix(base*0.5, base, n)*body + hot*veins*(0.7+1.1*uIntensity)*body;
    float core=exp(-6.0*r)*(0.4+0.7*uIntensity); col+=hot*core*0.5;
    float glow=exp(-3.2*r)*(0.12+0.35*uIntensity); col+=base*glow*(1.0-body);
    float alpha=clamp(body*0.95+glow,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // hologram — rotating wireframe globe (lat/long grid) with a thin rim
  hologram: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float mask=smoothstep(1.0,0.94,r);
    float t=iTime*(0.3+0.5*uIntensity);
    float rr=min(r,1.0); float z=sqrt(max(0.0,1.0-rr*rr));
    vec3 p=vec3(uv,z); float ca=cos(t),sa=sin(t); p.xz=mat2(ca,-sa,sa,ca)*p.xz;
    float lat=asin(clamp(p.y,-1.0,1.0)); float lon=atan(p.x,p.z);
    float latl=smoothstep(0.06,0.0, abs(fract(lat*3.8)-0.5));
    float lonl=smoothstep(0.055,0.0, abs(fract(lon*1.2732)-0.5));
    float lines=max(latl,lonl)*(0.35+0.65*z)*mask;
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+30.0);
    float rim=smoothstep(0.90,0.99,r)*smoothstep(1.02,0.93,r);
    vec3 col=mix(base,tone,0.3)*lines*(0.9+1.1*uIntensity) + base*rim*(0.9+1.2*uIntensity);
    float glow=exp(-3.4*r)*(0.08+0.25*uIntensity); col+=base*glow*(1.0-mask);
    float alpha=clamp(lines + rim + glow*0.35, 0.0, 1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // nova — radiant soft light-rays from a white-hot core (seamless via sin of angle)
  nova: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv); float a=atan(uv.y,uv.x);
    float t=iTime*(0.3+0.6*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+30.0);
    float rays=0.5+0.5*sin(a*16.0 + sin(a*3.0+t)*2.0); rays=pow(rays,3.0);
    float halo=exp(-3.0*r);
    float core=exp(-7.0*r)*(0.8+1.0*uIntensity);
    vec3 col=mix(base,tone,rays)*halo*(0.4+0.9*rays)*(0.7+0.8*uIntensity);
    col+=mix(tone,vec3(1.0),0.6)*core;
    float alpha=clamp(halo*(0.35+0.6*rays)+core,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.9))+dith(),alpha);
  }`,

  // hud — sci-fi interface: concentric rings + tick marks + a rotating radar sweep
  hud: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv); float a=atan(uv.y,uv.x);
    float t=iTime*(0.4+0.8*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+30.0);
    float ring=smoothstep(0.025,0.0,abs(r-0.74));
    float ring2=smoothstep(0.018,0.0,abs(r-0.52));
    float ticks=smoothstep(0.5,0.95,sin(a*40.0))*smoothstep(0.05,0.0,abs(r-0.66));
    float sweep=pow(0.5+0.5*cos(a - t*2.0),6.0)*smoothstep(0.78,0.30,r);
    float core=exp(-10.0*r)*(0.4+0.6*uIntensity);
    vec3 col=base*(ring+ring2*0.6+ticks)*(0.7+0.9*uIntensity);
    col+=tone*sweep*(0.8+1.0*uIntensity);
    col+=mix(base,vec3(1.0),0.5)*core;
    float alpha=clamp(ring+ring2*0.6+ticks+sweep*0.9+core,0.0,1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,

  // singularity — dark event-horizon core, bright photon ring, swirling accretion disk
  singularity: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv); float a=atan(uv.y,uv.x);
    float t=iTime*(0.4+0.8*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+40.0);
    float bright=0.5+0.5*sin(a*3.0 - t*3.0 + r*5.0);
    float tex=fbm(uv*4.0 + t*0.3);
    float disk=smoothstep(0.20,0.32,r)*smoothstep(0.78,0.42,r)*(0.35+0.9*bright)*(0.55+0.7*tex);
    float photon=smoothstep(0.035,0.0,abs(r-0.19));
    vec3 col=mix(base,tone,bright)*disk*(0.8+0.9*uIntensity);
    col+=mix(tone,vec3(1.0),0.6)*photon*(0.9+1.0*uIntensity);
    float glow=exp(-2.6*r)*(0.07+0.2*uIntensity)*smoothstep(0.14,0.22,r); col+=base*glow;
    float alpha=clamp(disk + photon + glow*0.4, 0.0, 1.0);
    gl_FragColor=vec4(pow(max(col,0.0),vec3(0.85))+dith(),alpha);
  }`,
};

// --- program management (switchable) -------------------------------------
function compile(type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src); gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) console.error('shader:', gl.getShaderInfoLog(s));
  return s;
}
const buf = gl.createBuffer();
gl.bindBuffer(gl.ARRAY_BUFFER, buf);
gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
gl.enable(gl.BLEND);
gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

let prog = null, uRes, uTime, uHue, uInt, uSatLoc, design = 'plasma';
function setDesign(name) {
  const frag = SHADERS[name] || SHADERS.plasma;
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl.VERTEX_SHADER, VERT));
  gl.attachShader(p, compile(gl.FRAGMENT_SHADER, frag));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) { console.error('link:', gl.getProgramInfoLog(p)); return; }
  gl.useProgram(p);
  const aloc = gl.getAttribLocation(p, 'p');
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.enableVertexAttribArray(aloc);
  gl.vertexAttribPointer(aloc, 2, gl.FLOAT, false, 0, 0);
  uRes = gl.getUniformLocation(p, 'iResolution');
  uTime = gl.getUniformLocation(p, 'iTime');
  uHue = gl.getUniformLocation(p, 'uHue');
  uInt = gl.getUniformLocation(p, 'uIntensity');
  uSatLoc = gl.getUniformLocation(p, 'uSat');
  if (prog) gl.deleteProgram(prog);
  prog = p; design = SHADERS[name] ? name : 'plasma';
}
setDesign('plasma');

function resize() {
  const d = window.devicePixelRatio || 1;
  canvas.width = Math.floor(window.innerWidth * d);
  canvas.height = Math.floor(window.innerHeight * d);
  gl.viewport(0, 0, canvas.width, canvas.height);
}
window.addEventListener('resize', resize); resize();

// ---- state → orb look ----
let agentState = 'off', speaking = false, recording = false, special = null;
let hue = 180, intensity = 0.32, tHue = 180, tInt = 0.32;
let sat = 1.0, tSat = 1.0;    // uSat: offline desaturates to true grey (not "dim red")
let userHue = null;   // null = auto (state-reactive color); a number = user-picked fixed hue
// Local, instant feedback — none of these wait on a core round-trip:
let hover = false, hoverEnv = 0;   // pointer over the disc → slight lift
let flash = 0;                     // press / heard pulse → decaying brightness spike
let micLevel = 0, lvlEnv = 0;      // live input level (WS "level") → voice-reactive breathing

function retarget() {
  // Core unreachable: the orb must not keep animating as if all is well — go grey/dim
  // so a dead core is VISIBLE (it silently reconnects and recolors when the core is back).
  tSat = offline ? 0.0 : 1.0;
  if (offline) { tHue = 0; tInt = 0.08; return; }
  if (special === 'preview') { tHue = 35; tInt = 0.85; }
  else if (speaking) { tHue = 168; tInt = 0.9; }
  else if (agentState === 'active') { tHue = 255; tInt = 0.7; }   // thinking
  else if (recording) { tHue = 188; tInt = 1.0; }                 // open-mic listening
  else if (agentState === 'paused') { tHue = 210; tInt = 0.06; }
  else { tHue = 180; tInt = 0.32; }
  // A user-picked color pins the hue; state still drives intensity/animation (so it stays THEIR
  // color while remaining reactive). Paused stays dim regardless.
  if (userHue !== null) tHue = userHue;
}

const t0 = performance.now();
let lastFrame = t0, rafId = null;
function frame(now) {
  const time = (now - t0) / 1000;
  // Time-based smoothing (λ=5/s ≈ the old 0.08/frame at 60fps) — a per-frame constant made
  // state transitions run 2.4× faster on a 144Hz display than on 60Hz.
  const dt = Math.min((now - lastFrame) / 1000, 0.1); lastFrame = now;
  const k = 1 - Math.exp(-5.0 * dt);
  const dh = ((tHue - hue + 540) % 360) - 180;   // shortest path around the hue wheel
  hue = (hue + dh * k + 360) % 360;
  intensity += (tInt - intensity) * k;
  sat += (tSat - sat) * k;
  // Voice-reactive envelope: fast attack (take the level immediately), slow release —
  // the classic VU behavior that makes "it hears me" visceral instead of a flat glow.
  lvlEnv = Math.max(micLevel, lvlEnv * Math.exp(-2.5 * dt));
  hoverEnv += ((hover ? 1 : 0) - hoverEnv) * (1 - Math.exp(-12 * dt));
  flash *= Math.exp(-5.0 * dt);
  let disp = intensity;
  if (recording && !speaking) disp = intensity * (0.45 + 0.55 * lvlEnv);   // breathe with the voice
  if (speaking) disp = Math.min(1.0, intensity + 0.12 * Math.sin(time * 9.0));
  disp = Math.min(1.0, disp + hoverEnv * 0.08 + flash * 0.4);
  gl.uniform2f(uRes, canvas.width, canvas.height);
  gl.uniform1f(uTime, time);
  gl.uniform1f(uHue, hue);
  gl.uniform1f(uInt, disp);
  gl.uniform1f(uSatLoc, sat);
  gl.clearColor(0, 0, 0, 0);
  gl.clear(gl.COLOR_BUFFER_BIT);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  rafId = requestAnimationFrame(frame);
}
rafId = requestAnimationFrame(frame);
// Never render an invisible orb — an always-on app shouldn't burn GPU while hidden.
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { if (rafId !== null) { cancelAnimationFrame(rafId); rafId = null; } }
  else if (rafId === null) { lastFrame = performance.now(); rafId = requestAnimationFrame(frame); }
});

// ---- websocket ----
let ws = null, offline = false, offlineTimer = null;
function connect() {
  ws = new WebSocket(WS_URL);
  ws.onopen = () => {
    if (offlineTimer) { clearTimeout(offlineTimer); offlineTimer = null; }
    offline = false; retarget();
  };
  ws.onclose = () => {
    // brief reconnects (core restart) shouldn't flicker; >5s down = genuinely offline
    if (!offlineTimer) offlineTimer = setTimeout(() => { offline = true; retarget(); }, 5000);
    setTimeout(connect, 1000);
  };
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === 'state') agentState = m.state;
    else if (m.type === 'recording') { recording = m.on; if (!m.on) { micLevel = 0; lvlEnv = 0; } }
    else if (m.type === 'speaking') speaking = m.on;
    else if (m.type === 'level') { micLevel = Number(m.value) || 0; return; }   // ~10Hz, no retarget
    else if (m.type === 'heard') { flash = Math.max(flash, m.addressed ? 0.5 : 0.3); return; }
    else if (m.type === 'orb') setDesign(m.value);          // design switch
    else if (m.type === 'orb_color') {                      // 'auto' or a hue 0-360
      userHue = (m.value === 'auto' || m.value == null) ? null : Number(m.value);
    }
    else if (m.type === 'action') {
      if (m.status === 'preview') special = 'preview';
      else if (['done', 'canceled', 'killed', 'error'].includes(m.status)) special = null;
    }
    retarget();
  };
}
function send(o) { if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(o)); }
connect();

// ---- interactions ----
// Single-click talks INSTANTLY — this is the product's most frequent gesture, and the old
// 220ms double-click disambiguation window taxed every one of them. The panel moved to
// right-click / tray / Ctrl+Alt+O. A rapid second click (old double-click habit) is
// swallowed so the mic doesn't chirp on-then-off.
let lastClick = 0, suppressClick = false;
canvas.addEventListener('click', () => {
  if (suppressClick) { suppressClick = false; return; }   // the "click" was a drag release
  const now = performance.now();
  if (now - lastClick < 300) return;
  lastClick = now;
  send({ type: 'listen_toggle' });
});
canvas.addEventListener('contextmenu', (e) => { e.preventDefault(); window.overlay.toggleApp(); });

// Press feedback is LOCAL and immediate — the state color change waits on a core
// round-trip, so without this a click on a busy/offline core looks like a dead click.
canvas.addEventListener('mousedown', (e) => { if (e.button === 0) flash = Math.max(flash, 0.6); });

// Drag to reposition (5px threshold separates it from click-to-talk). Screen coords stay
// valid while the window moves under the cursor; the release click is suppressed.
let dragFrom = null, dragging = false;
canvas.addEventListener('mousedown', (e) => {
  if (e.button !== 0) return;
  suppressClick = false;   // a stale suppress (drag released off-canvas → no click event) must not eat this press
  dragFrom = { x: e.screenX, y: e.screenY };
  dragging = false;
});
window.addEventListener('mousemove', (e) => {
  if (dragFrom && (e.buttons & 1)) {
    const dx = e.screenX - dragFrom.x, dy = e.screenY - dragFrom.y;
    if (!dragging && Math.hypot(dx, dy) > 5) dragging = true;
    if (dragging && (dx || dy)) {
      window.overlay.orbDrag(dx, dy);
      dragFrom = { x: e.screenX, y: e.screenY };
    }
  }
});
window.addEventListener('mouseup', (e) => {
  if (e.button !== 0) return;
  if (dragging) { suppressClick = true; window.overlay.orbDragEnd(); }
  dragFrom = null; dragging = false;
});

// click-through everywhere except over the orb disc (keeps your screen usable);
// the same hit-test drives the hover lift.
let through = true;
window.addEventListener('mousemove', (e) => {
  const cx = window.innerWidth / 2, cy = window.innerHeight / 2;
  const over = Math.hypot(e.clientX - cx, e.clientY - cy) < Math.min(cx, cy) * 0.92;
  hover = over || dragging;
  if (dragging) return;                       // never re-enable click-through mid-drag
  if (over && through) { through = false; window.overlay.setClickThrough(false); }
  else if (!over && !through) { through = true; window.overlay.setClickThrough(true); }
});
window.addEventListener('mouseout', () => { if (!dragging) hover = false; });

window.overlay.onHotkey((name) => {
  if (name === 'talk') send({ type: 'listen_toggle' });
  else if (name === 'pause') send({ type: agentState === 'paused' ? 'resume' : 'pause' });
  else if (name === 'kill') send({ type: 'kill' });
});

// Turn-off: forward the core shutdown over this window's WS too (belt-and-suspenders
// so the core is told to stop even if the panel's socket is down).
if (window.overlay.onCoreShutdown) window.overlay.onCoreShutdown(() => send({ type: 'shutdown' }));
