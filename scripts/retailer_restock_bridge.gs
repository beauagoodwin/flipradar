const LOCKS = [
  {
    "id": "needoh-gumdrop-target",
    "retailer": "Target",
    "retailer_item_id": "1012454167"
  },
  {
    "id": "needoh-fuzz-ball-target",
    "retailer": "Target",
    "retailer_item_id": "94619823"
  },
  {
    "id": "needoh-nice-cube-glow-target",
    "retailer": "Target",
    "retailer_item_id": "1012454169"
  },
  {
    "id": "needoh-candy-swirl-target",
    "retailer": "Target",
    "retailer_item_id": "95271189"
  },
  {
    "id": "needoh-wow-flake-target",
    "retailer": "Target",
    "retailer_item_id": "95256948"
  },
  {
    "id": "needoh-glitter-glow-target",
    "retailer": "Target",
    "retailer_item_id": "94619824"
  },
  {
    "id": "needoh-cloud-pleaser-target",
    "retailer": "Target",
    "retailer_item_id": "94998268"
  },
  {
    "id": "needoh-nice-cube-candy-swirl-blue-seven",
    "retailer": "Blue Seven",
    "retailer_item_id": "needoh-swirl-nice-cube-max-3-per-customer-copy"
  },
  {
    "id": "needoh-color-change-cube-blue-seven",
    "retailer": "Blue Seven",
    "retailer_item_id": "needoh-color-changing-cube"
  },
  {
    "id": "needoh-nice-cube-glow-blue-seven",
    "retailer": "Blue Seven",
    "retailer_item_id": "glow-nice-cube-nee-doh"
  }
];

// Install only in a dedicated mailbox. No retailer logins, scraping or purchase actions.
const GH = 'https://api.github.com/repos/beauagoodwin/flipradar/actions/workflows/monitor.yml/dispatches';
const AGE = 40 * 60 * 1000;

function domainsFor(retailer, extra) {
  const base = retailer === 'Target' ? ['target.com'] : ['myblueseven.com'];
  return base.concat(Array.isArray(extra[retailer]) ? extra[retailer] : [])
    .filter(x => typeof x === 'string' && /^[a-z0-9.-]+$/.test(x));
}

function senderIsAllowed(from, auth, retailer, extra) {
  const email = String(from).toLowerCase().match(/([a-z0-9._%+-]+@([a-z0-9.-]+))>?\s*$/);
  if (!email) return false;
  const domain = email[2];
  const matches = domainsFor(retailer, extra).some(d => domain === d || domain.endsWith('.' + d));
  // Require a passing aligned DMARC result on Gmail's authentication header.
  // If a sender uses a different authenticated provider, review it before adding it.
  const alignment = String(auth).toLowerCase().match(/\bdmarc=pass\b[^;\r\n]*\bheader\.from=([a-z0-9.-]+)/);
  return matches && /^\s*mx\.google\.com\s*;/i.test(String(auth)) &&
    !!alignment && (domain === alignment[1] || domain.endsWith('.' + alignment[1]));
}

function matchNotices(subject, body, from, auth, extra) {
  // Do not match confirmation emails ("we'll notify you"), orders or generic promotions.
  if (!/\b(back in stock|back in-store|available again|back in stock alert|now available)\b/i.test(subject)) return [];
  if (/\b(sign.?up|subscription|confirm|order|notify me|notification request)\b/i.test(subject)) return [];
  const hits = new Set();
  const target = /https:\/\/(?:www\.)?target\.com\/p\/(?:[^\s<>"'/?#]+\/)?-\/A-(\d+)(?=[/?#\s<>"'&]|$)/gi;
  const blue = /https:\/\/(?:www\.)?myblueseven\.com\/(?:collections\/[a-z0-9-]+\/)?products\/([a-z0-9-]+)(?=[/?#\s<>"'&]|$)/gi;
  for (const [retailer, pattern] of [['Target',target],['Blue Seven',blue]]) {
    if (!senderIsAllowed(from, auth, retailer, extra)) continue;
    for (const m of body.matchAll(pattern)) {
      const row = LOCKS.find(p => p.retailer === retailer && p.retailer_item_id === m[1]);
      if (row) hits.add(row.id);
    }
  }
  // A multi-product promo isn't an exact, single-product restock alert.
  return hits.size === 1 ? [...hits] : [];
}

function digest(text) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, text)
    .map(b => ('0'+(b & 255).toString(16)).slice(-2)).join('');
}

function dispatch(token, inputs) {
  const res = UrlFetchApp.fetch(GH, {
    method:'post', contentType:'application/json', followRedirects:false, muteHttpExceptions:true,
    headers:{Authorization:'Bearer '+token, Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'},
    payload:JSON.stringify({ref:'main',inputs:inputs})
  });
  if (res.getResponseCode() !== 204 && res.getResponseCode() !== 200) {
    throw new Error('GitHub dispatch failed (HTTP '+res.getResponseCode()+'). Check token permissions.');
  }
}

// Run once manually; approve mailbox/trigger permissions in this dedicated Google account.
function installFlipRadar() {
  const props=PropertiesService.getScriptProperties();
  if (!props.getProperty('GITHUB_ACTIONS_TOKEN')) throw new Error('Set GITHUB_ACTIONS_TOKEN in Script Properties first.');
  // Validate dispatch before installing a recurring task.
  dispatch(props.getProperty('GITHUB_ACTIONS_TOKEN'), {mode:'test-alert', notices:'[]'});
  for (const trigger of ScriptApp.getProjectTriggers()) {
    if (trigger.getHandlerFunction() === 'pollRetailerRestocks') ScriptApp.deleteTrigger(trigger);
  }
  ScriptApp.newTrigger('pollRetailerRestocks').timeBased().everyMinutes(5).create();
  // The user's existing Discord webhook stays in GitHub Secrets.
}

function pollRetailerRestocks() {
  const lock=LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    const props=PropertiesService.getScriptProperties();
    const token=props.getProperty('GITHUB_ACTIONS_TOKEN');
    if (!token) throw new Error('Missing GITHUB_ACTIONS_TOKEN.');
    const extra=JSON.parse(props.getProperty('REVIEWED_SENDER_DOMAINS') || '{}');
    const now=Date.now(), seen=JSON.parse(props.getProperty('SEEN_NOTICES')||'{}');
    const batch=[];
    for (const thread of GmailApp.search('newer_than:1d {subject:"back in stock" subject:"available again" subject:"now available"}',0,50)) {
      for (const msg of thread.getMessages()) {
        const stamp=msg.getDate().getTime();
        if (stamp>now || now-stamp>AGE) continue;
        const body=msg.getPlainBody()+'\n'+msg.getBody();
        for(const id of matchNotices(msg.getSubject(),body,msg.getFrom(),msg.getHeader('Authentication-Results'),extra)) {
          const key=digest(msg.getId()+'|'+id);
          if (!seen[key] && !batch.some(n=>n.notice_id===key) && batch.length<20) {
            batch.push({listing_id:id,observed_at:new Date(stamp).toISOString(),notice_id:key});
          }
        }
      }
    }
    if (batch.length) {
      dispatch(token,{mode:'restock-email',notices:JSON.stringify(batch)});
      // A 204 means accepted for execution, not that Discord has delivered yet.
      for (const n of batch) seen[n.notice_id]=now;
    }
    for(const k of Object.keys(seen)) if(now-seen[k]>86400000) delete seen[k];
    props.setProperty('SEEN_NOTICES',JSON.stringify(seen));
    console.log('Exact retailer notices accepted by GitHub: '+batch.length);
  } finally { lock.releaseLock(); }
}
