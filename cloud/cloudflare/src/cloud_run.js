// Cloud Run Admin API, authenticated as the dedicated dispatcher service account.
function base64url(bytes) {
  return btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
}

async function accessToken(env) {
  const credentials = JSON.parse(env.CLOUD_RUN_DISPATCHER_KEY || '{}');
  const { client_email: email, private_key: pem } = credentials;
  if (!email || !pem) throw new Error('Cloud Run dispatcher credentials are missing');
  const encode = value => base64url(new TextEncoder().encode(JSON.stringify(value)));
  const now = Math.floor(Date.now() / 1000);
  const unsigned = encode({ alg: 'RS256', typ: 'JWT' }) + '.' + encode({
    iss: email, aud: 'https://oauth2.googleapis.com/token',
    scope: 'https://www.googleapis.com/auth/cloud-platform', iat: now, exp: now + 300,
  });
  const pkcs8 = Uint8Array.from(atob(pem.replace(/-----(?:BEGIN|END) PRIVATE KEY-----|\s+/g, '')), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey('pkcs8', pkcs8, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['sign']);
  const signature = await crypto.subtle.sign('RSASSA-PKCS1-v1_5', key, new TextEncoder().encode(unsigned));
  const result = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST', body: new URLSearchParams({
      grant_type: 'urn:ietf:params:oauth:grant-type:jwt-bearer',
      assertion: unsigned + '.' + base64url(new Uint8Array(signature)),
    }),
  });
  if (!result.ok) throw new Error(`Google OAuth returned HTTP ${result.status}`);
  return result.json();
}

export class CloudRun {
  constructor(env) {
    this.env = env;
    this.token = null;
    this.tokenRequest = null;
  }

  async tokenValue() {
    if (this.token?.until > Date.now()) return this.token.value;
    this.tokenRequest ||= accessToken(this.env);
    try {
      const result = await this.tokenRequest;
      this.token = { value: result.access_token, until: Date.now() + (result.expires_in - 60) * 1000 };
      return this.token.value;
    } finally {
      this.tokenRequest = null;
    }
  }

  async call(suffix, body) {
    const segments = [this.env.CLOUD_RUN_PROJECT, this.env.CLOUD_RUN_REGION, this.env.CLOUD_RUN_JOB];
    if (!segments.every(value => /^[a-z][a-z0-9-]*$/.test(value || ''))) {
      throw new Error('Set a valid Cloud Run project, region and job name');
    }
    const [project, region, job] = segments;
    const url = `https://run.googleapis.com/v2/projects/${project}/locations/${region}/jobs/${job}${suffix}`;
    const headers = { Authorization: `Bearer ${await this.tokenValue()}` };
    if (body) headers['Content-Type'] = 'application/json';
    return fetch(url, { headers, method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined });
  }

  async start(job) {
    return this.call(':run', {
      overrides: { containerOverrides: [{ env: [
        { name: 'BHULEKH_JOB_ID', value: job.id },
        { name: 'BHULEKH_GENERATION', value: String(job.generation) },
      ] }] },
    });
  }

  async completed(execution) {
    if (!/^[a-z][a-z0-9-]{0,62}$/.test(execution)) throw new Error('Invalid Cloud Run execution name');
    const response = await this.call(`/executions/${execution}`);
    if (!response.ok) throw new Error(`Cloud Run execution lookup returned HTTP ${response.status}`);
    return Boolean((await response.json()).completionTime);
  }
}
