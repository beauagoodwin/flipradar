// Run with node tests/test_restock_bridge.js. No Google or GitHub requests.
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const ctx=vm.createContext({});
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname,'../scripts/retailer_restock_bridge.gs'),'utf8'),ctx);
const verify=(domain)=>'mx.google.com; dkim=pass; dmarc=pass (p=REJECT) header.from='+domain+';';
const target='https://www.target.com/p/needoh-candy-swirl/-/A-95271189';
const blue='https://myblueseven.com/products/needoh-swirl-nice-cube-max-3-per-customer-copy';
const match=(subject,body,from,auth)=>Array.from(ctx.matchNotices(subject,body,from,auth,{}));
assert.deepEqual(match('Back in stock!',target,'Target <stock@target.com>',verify('target.com')),['needoh-candy-swirl-target']);
assert.deepEqual(match('Available again',blue,'Blue Seven <alerts@myblueseven.com>',verify('myblueseven.com')),['needoh-nice-cube-candy-swirl-blue-seven']);
assert.deepEqual(match('Your notification request: back in stock',target,'stock@target.com',verify('target.com')),[]);
assert.deepEqual(match('Back in stock',target,'stock@target.com','mx.google.com; dmarc=fail header.from=target.com;'),[]);
assert.deepEqual(match('Back in stock',target,'spoof@evil.test',verify('evil.test')),[]);
assert.deepEqual(match('Back in stock',target+' https://www.target.com/p/-/A-94619824','stock@target.com',verify('target.com')),[]);
assert.deepEqual(match('Back in stock',target+'0000','stock@target.com',verify('target.com')),[]);
assert.deepEqual(match('Back in stock','https://target.com.evil.test/p/-/A-95271189','stock@target.com',verify('target.com')),[]);
assert.deepEqual(match('Back in stock',blue,'stock@target.com',verify('target.com')),[]);
console.log('9 email-parser assertions passed.');
