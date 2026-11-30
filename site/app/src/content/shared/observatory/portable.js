export function portableRequest(payload) {
  return async (url, {signal}={}) => {
    if(signal?.aborted) throw new DOMException('Aborted','AbortError');
    const encoded=payload[url.replace(/^\.\//,'')];
    if(!encoded) return new Response(null,{status:404});
    const binary=atob(encoded);
    const bytes=Uint8Array.from(binary,c=>c.charCodeAt(0));
    const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    return new Response(stream);
  };
}
let cachedElement, cachedRequest;
export function embeddedRequest() {
  const element=document.getElementById('bond-portable-shards');
  if (!element) return undefined;
  if (element !== cachedElement) { cachedElement=element; cachedRequest=portableRequest(JSON.parse(element.textContent)); }
  return cachedRequest;
}
