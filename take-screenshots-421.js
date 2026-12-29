
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  
  // Desktop screenshot (1920px width)
  const desktopContext = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  const desktopPage = await desktopContext.newPage();
  await desktopPage.goto('https://ned-pool-prismatic-421-outco.pool-bs-843-preview.pages.dev/staging/pool-prismatic-421/');
  await desktopPage.screenshot({ path: '/home/ubuntu/work/stocking-20261229-1112/pool-prismatic-421-outcome/screenshot-desktop-1920.png', fullPage: true });
  console.log('Desktop screenshot saved');
  
  // Mobile screenshot (390px width)
  const mobileContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const mobilePage = await mobileContext.newPage();
  await mobilePage.goto('https://ned-pool-prismatic-421-outco.pool-bs-843-preview.pages.dev/staging/pool-prismatic-421/');
  await mobilePage.screenshot({ path: '/home/ubuntu/work/stocking-20261229-1112/pool-prismatic-421-outcome/screenshot-mobile-390.png', fullPage: true });
  console.log('Mobile screenshot saved');
  
  await browser.close();
})();
