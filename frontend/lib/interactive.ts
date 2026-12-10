'use client';
import { useSyncExternalStore } from 'react';

const subscribe = () => () => {};
const clientReady = () => true;
const serverReady = () => false;

// Avoid accepting form input before React can handle it on a cold page load.
export function useInteractive() {
  return useSyncExternalStore(subscribe, clientReady, serverReady);
}
