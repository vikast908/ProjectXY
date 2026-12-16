// Orb window — a WebGL ambient "presence", driven by agent state. Voice + state only;
// it never shows text. Single-click = talk (instant), right-click = panel.
// Multiple switchable designs (set from the panel → core → 'orb' message).

const WS_URL = 'ws://127.0.0.1:8765';
const canvas = document.getElementById('orb');
const gl = canvas.getContext('webgl', { alpha: true, premultipliedAlpha: false, antialias: true });

const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }`;

// Shared GLSL header: uniforms + perceptual hue/3D noise/ACES tone-mapping helpers.
// uSat desaturates ALL designs through hue2rgb (offline = clean silver-grey).
const HEAD = `
precision highp float;
uniform vec2 iResolution; uniform float iTime; uniform float uHue; uniform float uIntensity;
uniform float uSat;
vec3 hue2rgb(float h){
  float r = radians(h);
  // Smooth perceptual cosine palette aligned to true hue wheel (0=R, 120=G, 240=B, 330=Pink).
  vec3 c = 0.5 + 0.5 * cos(r - vec3(0.0, 2.094395, 4.18879));
  c = mix(vec3(dot(c, vec3(0.299, 0.587, 0.114))), c, 0.94);
  float luma = dot(c, vec3(0.299, 0.587, 0.114));
  return mix(vec3(mix(0.42, 0.68, luma)), c, uSat);
}
vec3 aces(vec3 x){
  return clamp((x*(2.51*x+0.03))/(x*(2.43*x+0.59)+0.14), 0.0, 1.0);
}
mat2 rot2(float a){ float c=cos(a), s=sin(a); return mat2(c,-s,s,c); }
float hash(vec2 p){ return fract(sin(dot(p, vec2(41.3,289.1)))*43758.5453); }
float hash3(vec3 p){ return fract(sin(dot(p, vec3(127.1,311.7,74.7)))*43758.5453123); }
float noise3(vec3 p){
  vec3 i=floor(p), f=fract(p);
  vec3 u=f*f*(3.0-2.0*f);
  float n000=hash3(i+vec3(0.0,0.0,0.0)), n100=hash3(i+vec3(1.0,0.0,0.0));
  float n010=hash3(i+vec3(0.0,1.0,0.0)), n110=hash3(i+vec3(1.0,1.0,0.0));
  float n001=hash3(i+vec3(0.0,0.0,1.0)), n101=hash3(i+vec3(1.0,0.0,1.0));
  float n011=hash3(i+vec3(0.0,1.0,1.0)), n111=hash3(i+vec3(1.0,1.0,1.0));
  float nx00=mix(n000,n100,u.x), nx10=mix(n010,n110,u.x);
  float nx01=mix(n001,n101,u.x), nx11=mix(n011,n111,u.x);
  return mix(mix(nx00,nx10,u.y), mix(nx01,nx11,u.y), u.z);
}
float fbm3(vec3 p){
  float v=0.0, a=0.5;
  for(int i=0;i<4;i++){ v+=a*noise3(p); p=p*2.03+vec3(13.1,7.7,19.3); a*=0.5; }
  return v;
}
vec2 uvpos(){ return (gl_FragCoord.xy*2.0 - iResolution)/min(iResolution.x,iResolution.y); }
float dith(){ return (hash(gl_FragCoord.xy*0.7)-0.5)*0.008; }
`;

// --- designs (each defines main()) ---------------------------------------
const SHADERS = {
  // 1. Volumetric 3D raymarched electric plasma filaments inside a Fresnel glass sphere
  plasma: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.35+0.65*uIntensity);
    float R=0.77;
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+42.0), comp=hue2rgb(uHue-35.0);
    vec3 col=vec3(0.0); float alpha=0.0;
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      vec3 n=normalize(vec3(uv,z));
      float fres=pow(1.0-max(n.z,0.0),3.0);
      vec3 accum=vec3(0.0); float trans=1.0;
      for(int i=0;i<16;i++){
        float fi=float(i)/15.0;
        vec3 p=vec3(uv, mix(z,-z,fi));
        p.xz=rot2(t*0.35)*p.xz;
        p.xy=rot2(t*0.18)*p.xy;
        vec3 q=p*2.6+vec3(0.0,-t*0.6,t*0.3);
        vec3 w=vec3(fbm3(q+3.1), fbm3(q+7.4), fbm3(q+11.2));
        float ridge=1.0-abs(2.0*fbm3(q+1.3*w)-1.0);
        float fil=pow(clamp(ridge,0.0,1.0),3.8);
        float radial=smoothstep(R,0.12,length(p));
        float dens=fil*radial*(0.15+0.19*uIntensity);
        vec3 sc=mix(mix(comp,base,w.x), tone, fil);
        sc+=vec3(1.0)*pow(fil,3.0)*(0.30+0.45*uIntensity);
        accum+=trans*sc*dens*1.9;
        trans*=(1.0-dens*0.72);
      }
      vec3 glass=base*0.05 + accum;
      float spec1=pow(max(dot(n, normalize(vec3(-0.45,0.6,0.75))),0.0),48.0);
      float spec2=pow(max(dot(n, normalize(vec3(0.55,-0.45,0.65))),0.0),18.0);
      glass+=mix(base,tone,0.5)*fres*(0.9+1.3*uIntensity);
      glass+=vec3(1.0)*(spec1*0.90+spec2*0.20);
      float edge=smoothstep(R,R-0.025,r);
      col=glass*edge; alpha=edge*0.97;
    }
    float halo=exp(-5.5*max(r-R+0.03,0.0))*(0.16+0.38*uIntensity)*smoothstep(1.0,R-0.05,r);
    col+=base*halo*(1.0-alpha*0.6);
    alpha=clamp(alpha+halo*0.7,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 2. Iridescent 3D liquid-glass sphere with sharp sculpted aurora curtains
  aurora: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.28+0.55*uIntensity);
    float R=0.77;
    vec3 base=hue2rgb(uHue), c2=hue2rgb(uHue+54.0), c3=hue2rgb(uHue-46.0);
    vec3 col=vec3(0.0); float alpha=0.0;
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      vec3 n=normalize(vec3(uv,z));
      float fres=pow(1.0-max(n.z,0.0),2.8);
      vec3 accum=vec3(0.0);
      for(int i=0;i<14;i++){
        float fi=float(i)/13.0;
        vec3 p=vec3(uv,mix(z*0.85,-z*0.85,fi));
        p.xy=rot2(0.45*sin(t*0.35)+fi*0.42)*p.xy;
        float wave=sin(p.x*3.4+t+sin(p.y*2.8-t*0.7)*1.4 + p.z*2.4);
        float ribbon=exp(-pow(wave*3.2,2.0));
        float env=smoothstep(R,0.16,length(p));
        vec3 rc=mix(mix(base,c2,0.5+0.5*sin(fi*4.5+t)), c3, fi*0.6);
        accum+=rc*ribbon*env*(0.24+0.30*uIntensity);
      }
      vec3 irid=mix(c2,c3,0.5+0.5*sin(fres*6.0+n.x*2.2-t));
      float spec=pow(max(dot(n,normalize(vec3(-0.42,0.62,0.72))),0.0),56.0);
      float rimSpec=pow(max(dot(n,normalize(vec3(0.45,-0.5,0.55))),0.0),22.0);
      vec3 body=base*0.04 + accum + irid*fres*(0.9+1.15*uIntensity) + vec3(1.0)*(spec*0.95+rimSpec*0.25);
      float edge=smoothstep(R,R-0.025,r);
      col=body*edge; alpha=edge*0.97;
    }
    float halo=exp(-5.5*max(r-R+0.03,0.0))*(0.14+0.35*uIntensity)*smoothstep(1.0,R-0.05,r);
    col+=mix(base,c2,0.4)*halo*(1.0-alpha*0.6);
    alpha=clamp(alpha+halo*0.65,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 3. Raymarched 3D precision optical rings + smooth lit specular + glowing core
  halo: HEAD + `
  float sdTorus(vec3 p, vec2 t){ vec2 q=vec2(length(p.xz)-t.x,p.y); return length(q)-t.y; }
  float mapHalo(vec3 p, float t){
    vec3 p1=p; p1.yz=rot2(0.95+0.25*sin(t*0.7))*p1.yz; p1.xz=rot2(t*0.65)*p1.xz;
    vec3 p2=p; p2.xy=rot2(-0.85+0.2*cos(t*0.5))*p2.xy; p2.yz=rot2(-t*0.85)*p2.yz;
    float d1=sdTorus(p1, vec2(0.56, 0.024+0.012*uIntensity));
    float d2=sdTorus(p2, vec2(0.42, 0.018+0.009*uIntensity));
    float dc=length(p)-(0.13+0.035*uIntensity);
    return min(dc,min(d1,d2));
  }
  vec3 normHalo(vec3 p, float t){
    vec2 e=vec2(0.0025,0.0);
    return normalize(vec3(
      mapHalo(p+e.xyy,t)-mapHalo(p-e.xyy,t),
      mapHalo(p+e.yxy,t)-mapHalo(p-e.yxy,t),
      mapHalo(p+e.yyx,t)-mapHalo(p-e.yyx,t)
    ));
  }
  void main(){
    vec2 uv=uvpos();
    float t=iTime*(0.45+0.9*uIntensity);
    vec3 ro=vec3(0.0,0.0,2.2), rd=normalize(vec3(uv*0.78,-1.6));
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+42.0);
    vec3 col=vec3(0.0); float alpha=0.0;
    float dMin=10.0; float td=0.0; vec3 pHit=ro;
    for(int i=0;i<28;i++){
      vec3 p=ro+rd*td;
      vec3 p1=p; p1.yz=rot2(0.95+0.25*sin(t*0.7))*p1.yz; p1.xz=rot2(t*0.65)*p1.xz;
      vec3 p2=p; p2.xy=rot2(-0.85+0.2*cos(t*0.5))*p2.xy; p2.yz=rot2(-t*0.85)*p2.yz;
      float d1=sdTorus(p1, vec2(0.56, 0.024+0.012*uIntensity));
      float d2=sdTorus(p2, vec2(0.42, 0.018+0.009*uIntensity));
      float dc=length(p)-(0.13+0.035*uIntensity);
      float d=min(dc,min(d1,d2));
      if(d<dMin){ dMin=d; pHit=p; }
      float g1=exp(-28.0*max(d1,0.0))*(0.08+0.11*uIntensity);
      float g2=exp(-30.0*max(d2,0.0))*(0.07+0.10*uIntensity);
      float gc=exp(-13.0*max(dc,0.0))*(0.11+0.16*uIntensity);
      float pulse1=0.55+0.45*sin(atan(p1.z,p1.x)*2.0-t*3.0);
      col+=base*g1*(0.7+0.9*pulse1) + tone*g2 + mix(tone,vec3(1.0),0.45)*gc;
      alpha+=g1+g2+gc;
      if(d<0.003 || td>3.4) break;
      td+=max(d*0.78, 0.025);
    }
    float surf=smoothstep(0.008,0.001,dMin);
    if(surf>0.01 && dMin<0.008){
      vec3 n=normHalo(pHit,t);
      float fres=pow(1.0-max(dot(n,-rd),0.0),3.0)*0.6;
      float spec=pow(max(dot(reflect(rd,n),normalize(vec3(-0.4,0.6,0.7))),0.0),38.0);
      vec3 sc=mix(base,tone,0.5)*(0.55+0.6*uIntensity) + tone*fres + vec3(1.0)*spec*0.75;
      col=mix(col, col*0.45+sc, surf);
      alpha=max(alpha, surf*0.96);
    }
    float mask=smoothstep(1.0,0.82,length(uv));
    gl_FragColor=vec4(aces(col)*mask+dith(),clamp(alpha*mask,0.0,1.0));
  }`,

  // 4. Refractive optical glass orb with internal acoustic caustic shells
  pulse: HEAD + `
  void main(){
    vec2 uv=uvpos();
    float breathe=0.02*sin(iTime*(1.3+2.2*uIntensity));
    float R=0.75+breathe+0.03*uIntensity;
    float r=length(uv);
    float t=iTime*(0.8+1.6*uIntensity);
    vec3 base=hue2rgb(uHue+8.0*sin(iTime*0.6)), tone=hue2rgb(uHue+38.0);
    vec3 col=vec3(0.0); float alpha=0.0;
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      vec3 n=normalize(vec3(uv,z));
      float fres=pow(1.0-max(n.z,0.0),2.8);
      // Internal concentric caustic waves refracted inside the sphere
      vec2 refUv=uv*(0.85-0.25*n.z);
      float accum=0.0;
      for(int i=0;i<10;i++){
        float fi=float(i)/9.0;
        vec3 p=vec3(refUv, mix(z*0.7,-z*0.7,fi));
        float rr=length(p);
        float shell=0.5+0.5*sin(rr*18.0-t*3.2+fbm3(p*3.5)*2.5);
        accum+=pow(shell,3.0)*smoothstep(R,0.05,rr)*0.22;
      }
      float core=exp(-5.0*r)*(0.45+0.85*uIntensity);
      float spec1=pow(max(dot(n,normalize(vec3(-0.45,0.6,0.72))),0.0),48.0);
      float spec2=pow(max(dot(n,normalize(vec3(0.5,-0.5,0.65))),0.0),18.0);
      vec3 body=base*0.09 + mix(base,tone,accum)*accum*(0.8+1.1*uIntensity)
                + mix(tone,vec3(1.0),0.45)*core + mix(base,tone,0.6)*fres*(1.0+1.4*uIntensity)
                + vec3(1.0)*(spec1*0.95+spec2*0.25);
      float edge=smoothstep(R,R-0.025,r);
      col=body*edge; alpha=edge*0.97;
    }
    float halo=exp(-5.2*max(r-R+0.03,0.0))*(0.15+0.40*uIntensity)*smoothstep(1.0,R-0.05,r);
    col+=base*halo*(1.0-alpha*0.6);
    alpha=clamp(alpha+halo*0.7,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 5. 3D rotating celestial star-globe with orbital meridian arcs & luminous core
  constellation: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float R=0.76;
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+48.0);
    float t=iTime*(0.28+0.85*uIntensity);
    vec3 col=vec3(0.0); float alpha=0.0;
    // Translucent dark-glass globe shell + orbital great circles
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      vec3 n=normalize(vec3(uv,z));
      float fres=pow(1.0-max(n.z,0.0),3.2);
      vec3 p=n; p.xz=rot2(t*0.4)*p.xz; p.xy=rot2(0.45)*p.xy;
      float arc1=exp(-45.0*abs(p.y));
      float arc2=exp(-45.0*abs(p.x*0.707+p.z*0.707));
      col+=base*0.06 + mix(base,tone,0.4)*fres*(0.65+0.9*uIntensity) + tone*(arc1+arc2)*0.28;
      alpha=smoothstep(R,R-0.02,r)*0.82;
    }
    // 28 3D stars on a Fibonacci sphere with sharp cores + soft diffraction bloom
    for(int i=0;i<28;i++){
      float fi=float(i);
      float y=1.0-(fi/27.0)*2.0; float rad=sqrt(max(0.0,1.0-y*y));
      float ang=fi*2.399963 + t*(0.8+0.25*sin(fi));
      vec3 pos=vec3(cos(ang)*rad, y, sin(ang)*rad);
      pos.yz=rot2(t*0.35)*pos.yz;
      float depth=0.35+0.65*(0.5+0.5*pos.z);
      float tw=0.72+0.28*sin(iTime*(2.2+3.5*hash(vec2(fi,1.7)))+fi);
      float d=length(uv - pos.xy*0.64);
      float starCore=exp(-pow(d/0.022,2.0));
      float starGlow=exp(-pow(d/(0.055+0.025*depth),2.0))*0.45;
      float b=(starCore+starGlow)*depth*tw*(0.75+0.85*uIntensity);
      col+=mix(base,tone,depth)*b + vec3(1.0)*starCore*depth*0.65;
      alpha+=b*0.75;
    }
    float core=exp(-9.0*r)*(0.25+0.5*uIntensity);
    col+=mix(base,vec3(1.0),0.35)*core; alpha+=core*0.5;
    float mask=smoothstep(1.0,0.82,r);
    gl_FragColor=vec4(aces(col)*mask+dith(),clamp(alpha*mask,0.0,1.0));
  }`,

  // 6. Centered tilted 3D volumetric spiral nebula inside a containment lens
  vortex: HEAD + `
  void main(){
    vec2 uv=uvpos();
    float t=iTime*(0.3+0.75*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+48.0), comp=hue2rgb(uHue-38.0);
    vec3 ro=vec3(0.0,0.0,2.0), rd=normalize(vec3(uv*0.82,-1.55));
    // Tilt camera/ray into 3D disk plane centered at origin
    ro.yz=rot2(0.58)*ro.yz; rd.yz=rot2(0.58)*rd.yz;
    vec3 col=vec3(0.0); float alpha=0.0;
    for(int i=0;i<14;i++){
      float sliceY=(float(i)/13.0-0.5)*0.22;
      float hitT=(sliceY-ro.y)/rd.y;
      if(hitT>0.0){
        vec3 p=ro+rd*hitT;
        float pr=length(p.xz);
        if(pr<0.88){
          float a=atan(p.z,p.x);
          float arm=a*2.0 - 6.8*log(pr+0.22) + t*2.5;
          float sw=pow(0.5+0.5*sin(arm),2.2);
          float dust=fbm3(p*4.0 + vec3(t*0.45, sliceY*4.0, -t*0.3));
          float radial=smoothstep(0.86,0.14,pr)*smoothstep(0.04,0.16,pr);
          float dens=sw*radial*(0.13+0.17*uIntensity)*(0.45+0.85*dust);
          col+=mix(mix(comp,base,dust), tone, sw)*dens*1.6;
          alpha+=dens;
        }
      }
    }
    float r=length(uv);
    float core=exp(-12.0*r)*(0.9+1.3*uIntensity);
    col+=mix(tone,vec3(1.0),0.65)*core;
    float rim=exp(-28.0*abs(r-0.76))*0.20*(0.5+uIntensity);
    col+=base*rim;
    float mask=smoothstep(1.0,0.82,r);
    gl_FragColor=vec4(aces(col)*mask+dith(),clamp((alpha+core+rim)*mask,0.0,1.0));
  }`,

  // 7. 3D spherical harmonic acoustic-wave glass orb
  ripple: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.7+1.7*uIntensity);
    float R=0.76;
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+38.0);
    vec3 col=vec3(0.0); float alpha=0.0;
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      vec3 p=vec3(uv,z);
      vec3 n=normalize(p);
      // Perturb 3D surface normal with concentric + spherical standing ripples
      float wave=sin(r*24.0-t*3.8)*0.18 + sin(p.y*16.0+t*2.4)*0.08;
      vec3 np=normalize(n + vec3(uv/(r+0.001),0.0)*wave*(0.5+0.8*uIntensity));
      float fres=pow(1.0-max(np.z,0.0),2.6);
      float rings=pow(0.5+0.5*sin(r*22.0-t*3.8),3.0);
      float spec=pow(max(dot(np,normalize(vec3(-0.45,0.6,0.72))),0.0),40.0);
      float core=exp(-6.5*r)*(0.55+0.9*uIntensity);
      vec3 body=base*0.08 + mix(base,tone,rings)*rings*(0.55+0.85*uIntensity)
                + tone*fres*(0.9+1.2*uIntensity) + mix(tone,vec3(1.0),0.5)*core
                + vec3(1.0)*spec*0.85;
      float edge=smoothstep(R,R-0.025,r);
      col=body*edge; alpha=edge*0.97;
    }
    // Outer acoustic shockwave pulse
    float pr=R + fract(t*0.28)*0.22;
    float waveOut=exp(-45.0*abs(r-pr))*(1.0-fract(t*0.28))*(0.5+0.8*uIntensity)*smoothstep(1.0,0.85,r);
    col+=tone*waveOut;
    alpha=clamp(alpha+waveOut,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 8. Volumetric 3D-turbulent living flame — tapered teardrop body, dancing tongues, hot core (no sphere shell)
  flame: HEAD + `
  void main(){
    vec2 uv=uvpos();
    float t=iTime*(0.85+1.35*uIntensity);
    // Shift base down slightly so the rising flame fills the canvas symmetrically without clipping top
    vec2 p=uv + vec2(0.0, 0.10);
    float h=clamp((p.y + 0.68) / 1.56, 0.0, 1.35);
    // Taper width: full rounded belly near base, narrowing smoothly into licking flame tongues
    float width=mix(0.62, 0.11, pow(clamp(h, 0.0, 1.0), 0.72)) * (0.92 + 0.16*uIntensity);
    // Lateral sway grows with height so the base stays anchored while tips dance
    float sway=sin(p.y*3.0 - t*3.0)*0.095*pow(h, 1.25);
    vec2 q=vec2(p.x - sway, p.y);
    // 3D domain-warped upward advection for organic flickering tongues
    vec3 np=vec3(q.x*2.6, q.y*2.1 - t*2.1, t*0.45);
    float n1=fbm3(np);
    float n2=fbm3(np*2.15 + vec3(n1*1.4, -t*1.6, n1*0.9));
    float turb=(n1*0.60 + n2*0.40) - 0.45;
    float dx=(q.x - turb*0.32*smoothstep(0.05, 0.85, h)) / max(width, 0.06);
    float dy=(p.y - 0.15*turb*h) / 0.78;
    float d=length(vec2(dx, dy));
    // Sharp outer silhouette of the flame + bright inner core channel
    float body=smoothstep(1.02, 0.24, d + 0.28*max(0.0, 0.5-n2)*h);
    float inner=smoothstep(0.70, 0.06, d) * smoothstep(0.95, 0.08, h);
    float hotCore=smoothstep(0.42, 0.0, length(vec2(q.x*1.55, (p.y+0.26)*1.25)));
    // Crisp flame wisps & licking structure
    float detail=0.65 + 0.55*smoothstep(0.32, 0.80, n1*0.55 + n2*0.45);
    float f=clamp(body*detail, 0.0, 1.25);
    vec3 deep=hue2rgb(uHue - 24.0), base=hue2rgb(uHue), hot=hue2rgb(uHue + 26.0);
    vec3 coreWhite=mix(vec3(0.92), vec3(1.0, 0.96, 0.86), uSat);
    vec3 col=mix(deep*0.65, base, smoothstep(0.15, 0.65, f));
    col=mix(col, hot*1.15, smoothstep(0.20, 0.85, inner));
    col=mix(col, coreWhite*1.25, pow(hotCore, 1.5)*(0.65 + 0.45*uIntensity));
    col*=(0.85 + 0.75*uIntensity);
    // Soft ember glow around the flame belly (fades cleanly to zero before canvas edges)
    float r=length(uv);
    float glow=exp(-3.8*length(uv + vec2(0.0, 0.10)))*(0.16 + 0.34*uIntensity)*smoothstep(1.0, 0.72, r);
    col = col*f + base*glow*(1.0 - clamp(f, 0.0, 1.0)*0.7);
    float mask=smoothstep(1.0, 0.84, r);
    float alpha=clamp((f*1.15 + glow*0.75)*mask, 0.0, 1.0);
    gl_FragColor=vec4(aces(col)*mask+dith(), alpha);
  }`,

  // 9. Raymarched 3D refractive translucent crystal prism (AA silhouette + jewel depth)
  crystal: HEAD + `
  float sdOctahedron(vec3 p, float s){
    p=abs(p); return (p.x+p.y+p.z-s)*0.57735027;
  }
  float mapGem(vec3 p, float t){
    p.xz=rot2(t*0.55)*p.xz;
    p.xy=rot2(0.45+0.25*sin(t*0.4))*p.xy;
    float d1=sdOctahedron(p, 0.86);
    vec3 q=p; q.xz=rot2(0.7854)*q.xz; q.yz=rot2(0.6)*q.yz;
    float d2=sdOctahedron(q, 0.88);
    return max(d1, d2);
  }
  vec3 calcNorm(vec3 p, float t){
    vec2 e=vec2(0.002,0.0);
    return normalize(vec3(
      mapGem(p+e.xyy,t)-mapGem(p-e.xyy,t),
      mapGem(p+e.yxy,t)-mapGem(p-e.yxy,t),
      mapGem(p+e.yyx,t)-mapGem(p-e.yyx,t)
    ));
  }
  void main(){
    vec2 uv=uvpos();
    float t=iTime*(0.4+0.8*uIntensity);
    vec3 ro=vec3(0.0,0.0,2.1), rd=normalize(vec3(uv*0.78,-1.55));
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+48.0), comp=hue2rgb(uHue-42.0);
    float td=0.0; float dMin=10.0; vec3 p=ro;
    for(int i=0;i<32;i++){
      p=ro+rd*td;
      float d=mapGem(p,t);
      dMin=min(dMin,d);
      if(d<0.0015 || td>3.2) break;
      td+=d;
    }
    vec3 col=vec3(0.0); float alpha=0.0;
    float edgeAA=smoothstep(0.008, 0.001, dMin);
    if(edgeAA>0.01 && dMin<0.008){
      vec3 n=calcNorm(p,t);
      float fres=pow(1.0-max(dot(n,-rd),0.0),2.6)*0.75;
      float diff1=max(dot(n,normalize(vec3(-0.6,0.7,0.6))),0.0);
      float diff2=max(dot(n,normalize(vec3(0.6,-0.5,0.4))),0.0);
      float spec=pow(max(dot(reflect(rd,n),normalize(vec3(-0.4,0.6,0.7))),0.0),48.0);
      // Translucent jewel interior: dark core + crisp facet dispersion + glowing heart
      float disp=fbm3(p*5.0+n*1.8);
      float heart=exp(-4.5*length(p.xy))*(0.45+0.75*uIntensity);
      vec3 facetCol=mix(base*0.09, mix(tone,comp,diff2), 0.28*diff1 + 0.30*disp);
      vec3 cGem=facetCol*(0.55+0.55*uIntensity) + mix(tone,vec3(1.0),0.4)*heart
                + tone*fres*(0.8+1.0*uIntensity) + vec3(1.0)*spec*0.85;
      col=cGem*edgeAA; alpha=edgeAA*0.95;
    }
    float r=length(uv);
    float glow=exp(-5.2*max(r-0.46,0.0))*(0.18+0.42*uIntensity)*smoothstep(1.0,0.72,r);
    col+=base*glow*(1.0-alpha*0.7);
    alpha=clamp(alpha+glow*0.75,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 10. Volumetric 3D fractured magma & dark obsidian crust orb
  molten: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.3+0.75*uIntensity);
    float R=0.77;
    vec3 base=hue2rgb(uHue), hot=mix(hue2rgb(uHue+32.0), vec3(1.0,0.95,0.86), 0.58);
    vec3 col=vec3(0.0); float alpha=0.0;
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      vec3 p=vec3(uv,z);
      vec3 n=normalize(p);
      vec3 pr=p; pr.xz=rot2(t*0.25)*pr.xz; pr.xy=rot2(t*0.12)*pr.xy;
      vec3 q=pr*2.8 + vec3(fbm3(pr*2.2+t*0.2), fbm3(pr.yzx*2.2-t*0.2), fbm3(pr.zxy*2.2));
      float crust=fbm3(q*1.5);
      float ridge=1.0-abs(2.0*fbm3(q*2.2)-1.0);
      float veins=pow(clamp(ridge,0.0,1.0),5.2);
      vec3 q2=(pr-vec3(0.0,0.0,0.18))*3.2;
      float deepHeat=pow(fbm3(q2+t*0.3),3.2)*0.45;
      float fres=pow(1.0-max(n.z,0.0),3.2);
      float spec=pow(max(dot(n,normalize(vec3(-0.45,0.6,0.7))),0.0),32.0)*(1.0-veins);
      vec3 rock=mix(vec3(0.025,0.03,0.045), base*0.12, crust);
      vec3 lava=mix(base, hot, veins)*(veins*(1.6+1.8*uIntensity) + deepHeat*(0.4+0.6*uIntensity));
      vec3 body=rock + lava + base*fres*(0.65+0.95*uIntensity) + vec3(1.0)*spec*0.32;
      float edge=smoothstep(R,R-0.025,r);
      col=body*edge; alpha=edge*0.98;
    }
    float halo=exp(-5.2*max(r-R+0.03,0.0))*(0.15+0.40*uIntensity)*smoothstep(1.0,R-0.05,r);
    col+=base*halo*(1.0-alpha*0.7);
    alpha=clamp(alpha+halo*0.75,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 11. Volumetric 3D projection hologram globe with front/back depth & scanlines
  hologram: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float R=0.77;
    float t=iTime*(0.35+0.6*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+36.0);
    vec3 col=vec3(0.0); float alpha=0.0;
    if(r<R){
      float z=sqrt(max(0.0,R*R-r*r));
      // Evaluate both front (+z) and back (-z) hemispheres for genuine 3D transparency
      for(int s=0;s<2;s++){
        float side=(s==0)?1.0:-1.0;
        vec3 p=normalize(vec3(uv, z*side));
        p.xy=rot2(0.22)*p.xy;
        p.xz=rot2(t*0.65)*p.xz;
        float lat=asin(clamp(p.y,-1.0,1.0));
        float lon=atan(p.x,p.z);
        float latL=smoothstep(0.065,0.0,abs(fract(lat*3.8197)-0.5));
        float lonL=smoothstep(0.055,0.0,abs(fract(lon*1.9098)-0.5));
        float eq=smoothstep(0.04,0.0,abs(p.y));
        float grid=max(max(latL,lonL), eq*1.1);
        float depthW=(s==0)?1.0:0.28;
        col+=mix(base,tone,0.35)*grid*depthW*(0.75+0.95*uIntensity);
        alpha+=grid*depthW*0.75;
      }
      // Subtle scanline sweep + glass rim + inner projector core
      float scan=0.82+0.18*sin(uv.y*70.0-t*6.0);
      float fres=pow(1.0-z/R,3.0);
      float core=exp(-7.0*r)*(0.35+0.6*uIntensity);
      col=col*scan + base*0.06 + base*fres*(0.85+1.1*uIntensity) + mix(tone,vec3(1.0),0.4)*core;
      float edge=smoothstep(R,R-0.02,r);
      col*=edge; alpha=clamp((alpha+fres*0.8+core+0.25)*edge,0.0,0.96);
    }
    float halo=exp(-6.0*max(r-R+0.02,0.0))*(0.12+0.30*uIntensity)*smoothstep(1.0,R-0.04,r);
    col+=base*halo*(1.0-alpha*0.7);
    alpha=clamp(alpha+halo*0.6,0.0,1.0);
    gl_FragColor=vec4(aces(col)+dith(),alpha);
  }`,

  // 12. 3D stellar nova corona (seamless 3D radial rays inside luminous orb)
  nova: HEAD + `
  void main(){
    vec2 uv=uvpos(); float r=length(uv);
    float t=iTime*(0.35+0.75*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+38.0);
    vec3 dir=normalize(vec3(uv, 0.32));
    dir.xy=rot2(t*0.25)*dir.xy;
    float ray1=fbm3(dir*5.5 + vec3(0.0,0.0,t*0.6));
    float ray2=fbm3(dir*11.0 - vec3(t*0.4,t*0.3,0.0));
    float rays=pow(clamp(ray1*0.65+ray2*0.45,0.0,1.0),2.6);
    float env=exp(-3.4*r);
    float core=exp(-9.5*r)*(0.9+1.3*uIntensity);
    float shell=exp(-28.0*abs(r-(0.46+0.05*uIntensity)))*(0.3+0.5*uIntensity);
    vec3 col=mix(base,tone,rays)*env*(0.4+2.1*rays)*(0.7+0.8*uIntensity);
    col+=mix(tone,vec3(1.0),0.7)*core + tone*shell;
    float mask=smoothstep(1.0,0.72,r);
    float alpha=clamp((env*(0.3+0.95*rays)+core+shell)*mask,0.0,1.0);
    gl_FragColor=vec4(aces(col)*mask+dith(),alpha);
  }`,

  // 13. 3D perspective-tilted gyroscopic optical scanner
  hud: HEAD + `
  void main(){
    vec2 uv=uvpos();
    float t=iTime*(0.45+0.9*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+35.0);
    // Perspective tilt for subtle 3D depth while staying centered
    vec3 p=vec3(uv, 0.0);
    vec2 p1=(rot2(0.18*sin(t*0.7))*uv);
    float r=length(uv), a=atan(uv.y,uv.x);
    float outer=smoothstep(0.022,0.0,abs(r-0.75));
    float mid=smoothstep(0.015,0.0,abs(r-0.55));
    float inner=smoothstep(0.012,0.0,abs(r-0.30));
    float ticks=smoothstep(0.55,0.95,sin(a*36.0))*smoothstep(0.042,0.0,abs(r-0.66));
    // Segmented arc rotating in opposite direction
    float seg=smoothstep(0.1,0.5,sin(a*3.0+t*1.8))*smoothstep(0.020,0.0,abs(r-0.43));
    float sweep=pow(0.5+0.5*cos(a-t*2.4),8.0)*smoothstep(0.75,0.22,r)*smoothstep(0.12,0.28,r);
    float core=exp(-12.0*r)*(0.55+0.85*uIntensity);
    float glass=smoothstep(0.76,0.73,r)*0.08;
    vec3 col=base*(glass+outer+mid*0.7+inner*0.6+ticks*0.85)*(0.65+0.85*uIntensity);
    col+=tone*(seg*0.95+sweep*(0.85+0.9*uIntensity)) + mix(tone,vec3(1.0),0.5)*core;
    float mask=smoothstep(1.0,0.82,r);
    float alpha=clamp((glass*2.5+outer+mid*0.7+inner*0.6+ticks+seg+sweep*0.85+core)*mask,0.0,1.0);
    gl_FragColor=vec4(aces(col)*mask+dith(),alpha);
  }`,

  // 14. Centered raymarched gravitational-lensing black hole + warped 3D accretion disk
  singularity: HEAD + `
  void main(){
    vec2 uv=uvpos();
    float t=iTime*(0.45+0.85*uIntensity);
    vec3 base=hue2rgb(uHue), tone=hue2rgb(uHue+42.0);
    vec3 ro=vec3(0.0,0.0,2.2), rd=normalize(vec3(uv*0.85,-1.65));
    vec3 p=ro; float bhR=0.18;
    vec3 acc=vec3(0.0); float accA=0.0;
    for(int i=0;i<28;i++){
      float pr=length(p);
      if(pr<bhR) break;
      float bend=0.022/(pr*pr+0.04);
      rd=normalize(rd - normalize(p)*bend);
      vec3 dp=p; dp.yz=rot2(0.36)*dp.yz;
      float diskMask=exp(-pow(dp.y*11.0,2.0))*smoothstep(0.24,0.34,pr)*smoothstep(0.92,0.46,pr);
      if(diskMask>0.01){
        float ang=atan(dp.z,dp.x);
        float doppler=0.65+0.35*cos(ang-0.6);
        float swirl=fbm3(vec3(dp.x*4.5, dp.z*4.5, t*0.6) + vec3(cos(ang),0.0,sin(ang))*t*0.4);
        float rings=0.55+0.45*sin(pr*26.0-t*2.6+swirl*3.0);
        float d=diskMask*rings*(0.22+0.26*uIntensity)*doppler;
        acc+=mix(base,mix(tone,vec3(1.0,0.95,0.85),0.35),rings)*d;
        accA+=d;
      }
      p+=rd*0.092;
      if(pr>2.8) break;
    }
    float r=length(uv);
    float bhCore=smoothstep(0.24,0.19,r);
    float photon=exp(-44.0*abs(r-0.235))*(0.95+1.2*uIntensity);
    vec3 col=acc*(1.0-bhCore*0.92) + mix(tone,vec3(1.0),0.65)*photon;
    float mask=smoothstep(1.0,0.82,r);
    float alpha=clamp((accA*1.6+photon+bhCore*0.96)*mask,0.0,1.0);
    gl_FragColor=vec4(aces(col)*mask+dith(),alpha);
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
