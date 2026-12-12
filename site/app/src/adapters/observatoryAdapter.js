const METHODS=['getMeta','queryBasket','listIssuers','getSelection','getTradesPage'];

/** Freeze the local/cloud read contract; every method is asynchronous. */
export function assertObservatoryAdapter(adapter) {
  if(!adapter||typeof adapter!=='object')throw new TypeError('ObservatoryAdapter is required');
  for(const method of METHODS)if(typeof adapter[method]!=='function')throw new TypeError(`ObservatoryAdapter.${method} is missing`);
  return adapter;
}

export const observatoryAdapterMethods=Object.freeze([...METHODS]);
