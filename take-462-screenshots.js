const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  
  const url = 'https://content-pool-prismatic-462-o.pool-bs-843-preview.pages.dev';
  
  // Desktop screenshot (1440px width)
  const desktopContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const desktopPage = await desktopContext.newPage();
  await desktopPage.goto(url);
  await desktopPage.screenshot({ path: '/home/ubuntu/work/stocking-20261229-1112/pool-prismatic-462-outcome/screenshot-desktop.png', fullPage: true });
  console.log('Desktop screenshot saved');
  
  // Mobile screenshot (390px width)
  const mobileContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const mobilePage = await mobileContext.newPage();
  await mobilePage.goto(url);
  await mobilePage.screenshot({ path: '/home/ubuntu/work/stocking-20261229-1112/pool-prismatic-462-outcome/screenshot-mobile.png', fullPage: true });
  console.log('Mobile screenshot saved');
  
  await browser.close();
})();