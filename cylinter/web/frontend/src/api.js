const API_BASE = '/api/selectROIs';

export async function fetchSamples() {
  const resp = await fetch(`${API_BASE}/samples`);
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function fetchImageMetadata(sample, channel = '__list__') {
  const resp = await fetch(`${API_BASE}/image/${encodeURIComponent(sample)}/${encodeURIComponent(channel)}`);
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function fetchGeoJson(sample) {
  const resp = await fetch(`${API_BASE}/geojson/${encodeURIComponent(sample)}`);
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function saveGeoJson(sample, geojson) {
  const resp = await fetch(`${API_BASE}/geojson/${encodeURIComponent(sample)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(geojson),
  });
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

export async function applyROIs() {
  const resp = await fetch(`${API_BASE}/apply`, { method: 'POST' });
  if (!resp.ok) throw new Error(await getErrorDetail(resp));
  return resp.json();
}

/**
 * 构造 Viv loadOmeTiff 使用的 OME-TIFF URL。
 * Viv 的 geotiff.js 会对此 URL 发起 Range Requests。
 * 必须返回绝对 URL，因为 Viv 内部使用 new URL() 解析。
 */
export function getTiffUrl(sample) {
  return `${window.location.origin}${API_BASE}/tiff/${encodeURIComponent(sample)}`;
}

async function getErrorDetail(resp) {
  try {
    const body = await resp.json();
    return body.detail || resp.statusText;
  } catch {
    return resp.statusText;
  }
}
