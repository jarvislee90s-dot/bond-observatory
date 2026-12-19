import base from './playwright.config.mjs';
export default {...base,testMatch:['phase1-screenshots.spec.mjs','phase1-ui-screenshots.spec.mjs','phase2-screenshots.spec.mjs'],testIgnore:undefined};
