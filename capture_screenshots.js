
const { chromium } = require('playwright');

(async() => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  
  // Desktop view 1280x800
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('https://3cede2ec.prismatic-engine.pages.dev', { waitUntil: 'networkidle' });
  await page.screenshot({ path: '/home/ubuntu/work/stocking-20261230-0457/pool-prismatic-635-outcome/desktop_1280x800.png', fullPage: false });
  
  // Mobile view 390x844
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload({ waitUntil: 'networkidle' });
  await page.screenshot({ path: '/home/ubuntu/work/stocking-20261230-0457/pool-prismatic-635-outcome/mobile_390x844.png', fullPage: false });
  
  await browser.close();
  console.log('Screenshots captured');
})();
