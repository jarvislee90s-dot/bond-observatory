const PROPERTIES=['fill','stroke','color','stroke-width','stroke-dasharray','stroke-linecap','stroke-linejoin','opacity','fill-opacity','stroke-opacity','font-family','font-size','font-weight','text-anchor'];
export function serializeSvgWithComputedTheme(svgElement){
  if(!svgElement)throw new Error('An attached SVG element is required');
  const clone=svgElement.cloneNode(true),sources=[svgElement,...svgElement.querySelectorAll('*')],targets=[clone,...clone.querySelectorAll('*')];
  const view=svgElement.ownerDocument.defaultView;
  sources.forEach((source,index)=>{
    const computed=view.getComputedStyle(source),target=targets[index];
    for(const property of PROPERTIES){const value=computed.getPropertyValue(property);if(value)target.setAttribute(property,value)}
  });
  const rootStyle=view.getComputedStyle(svgElement.ownerDocument.documentElement);
  let output=new view.XMLSerializer().serializeToString(clone);
  output=output.replace(/var\(--([\w-]+)(?:,[^)]+)?\)/g,(_,name)=>rootStyle.getPropertyValue('--'+name).trim());
  return output;
}
