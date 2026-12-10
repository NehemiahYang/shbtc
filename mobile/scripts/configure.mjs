// 빌드할 때 서버 주소·앱 이름·패키지 ID를 capacitor.config.json 에 써 넣습니다.
//   SERVER_URL=https://shbtc-app.onrender.com APP_ID=kr.or.shbtc.app node scripts/configure.mjs
import { writeFileSync, readFileSync } from 'node:fs';

const serverUrl = (process.env.SERVER_URL || '').trim().replace(/\/+$/, '');
const appId = (process.env.APP_ID || '').trim() || 'kr.or.shbtc.app';
const appName = (process.env.APP_NAME || '').trim() || '성현벧엘교회';

if (!/^https?:\/\/[^/\s]+/.test(serverUrl)) {
  console.error(`[configure] SERVER_URL 이 올바르지 않습니다: "${serverUrl}"`);
  console.error('            예: https://shbtc-app.onrender.com');
  process.exit(1);
}
if (!/^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$/.test(appId)) {
  console.error(`[configure] APP_ID 는 점으로 나뉜 패키지 이름이어야 합니다: "${appId}"`);
  process.exit(1);
}

const cleartext = serverUrl.startsWith('http://');
const config = {
  appId,
  appName,
  webDir: 'www',
  server: {
    url: serverUrl,
    cleartext,
    androidScheme: 'https',
  },
  android: {
    allowMixedContent: cleartext,
    backgroundColor: '#FAF7F2',
  },
};

writeFileSync('capacitor.config.json', JSON.stringify(config, null, 2) + '\n', 'utf8');
console.log('[configure] capacitor.config.json');
console.log(readFileSync('capacitor.config.json', 'utf8'));
if (cleartext) {
  console.warn('[configure] 주의: http 주소입니다. 실제 배포는 https 주소를 쓰세요.');
}
