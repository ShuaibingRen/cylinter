import { useState, useCallback, useRef } from 'react';
import { loadOmeTiff } from '@hms-dbmi/viv';

/**
 * 封装 Viv 的 loadOmeTiff 加载流程，支持后端 TIFF 转换轮询。
 *
 * 当后端返回 202（TIFF 正在转换为 tiled 格式）时，
 * 自动轮询 tiff-status 端点，转换完成后重试加载。
 *
 * 返回 { loader, metadata, isLoading, error, loadingProgress, loadImage }
 */

const POLL_INTERVAL = 3000; // 3 秒轮询间隔
const MAX_POLL_ATTEMPTS = 600; // 最多轮询 30 分钟

export function useImageLoader() {
  const [loader, setLoader] = useState(null);
  const [metadata, setMetadata] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(null);
  const [loadingProgress, setLoadingProgress] = useState('');
  const pollTimerRef = useRef(null);

  const loadImage = useCallback(async (url) => {
    // 清理之前的轮询
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }

    setIsLoading(true);
    setError(null);
    setLoadingProgress('Loading image...');
    console.log('[useImageLoader] loadOmeTiff starting, url:', url);

    try {
      // 先用 HEAD 请求检查是否需要转换（避免下载整个文件）
      const checkResp = await fetch(url, { method: 'HEAD' });
      console.log('[useImageLoader] HEAD check status:', checkResp.status);

      if (checkResp.status === 202) {
        // TIFF 正在转换，开始轮询
        console.log('[useImageLoader] TIFF conversion in progress, polling...');
        setLoadingProgress('Converting TIFF to tiled format for web viewing...');

        // 从 URL 中提取 sample 名称用于轮询
        const urlObj = new URL(url);
        const pathParts = urlObj.pathname.split('/');
        const sample = decodeURIComponent(pathParts[pathParts.length - 1]);
        const statusUrl = `${urlObj.origin}/api/selectROIs/tiff-status/${encodeURIComponent(sample)}`;

        // 轮询等待转换完成
        await new Promise((resolve, reject) => {
          let attempts = 0;
          const poll = async () => {
            attempts++;
            if (attempts > MAX_POLL_ATTEMPTS) {
              reject(new Error('TIFF conversion timed out'));
              return;
            }
            try {
              const statusResp = await fetch(statusUrl);
              const status = await statusResp.json();
              console.log(`[useImageLoader] poll #${attempts}:`, status);
              setLoadingProgress(status.progress || 'Converting...');

              if (status.status === 'ready' || status.status === 'done') {
                resolve();
                return;
              }
              if (status.status === 'error') {
                reject(new Error(`Conversion failed: ${status.progress}`));
                return;
              }
              // 继续轮询
              pollTimerRef.current = setTimeout(poll, POLL_INTERVAL);
            } catch (err) {
              reject(err);
            }
          };
          pollTimerRef.current = setTimeout(poll, POLL_INTERVAL);
        });

        setLoadingProgress('Conversion complete, loading image...');
      }

      // 转换完成（或不需要转换），用 Viv 加载
      console.log('[useImageLoader] calling loadOmeTiff...');
      const { data, metadata: meta } = await loadOmeTiff(url);
      console.log('[useImageLoader] loadOmeTiff success');
      console.log('[useImageLoader] data.length (pyramid levels):', data?.length);
      if (data && data[0]) {
        console.log('[useImageLoader] data[0].shape:', data[0].shape);
        console.log('[useImageLoader] data[0].dtype:', data[0].dtype);
        console.log('[useImageLoader] data[0].labels:', data[0].labels);
      }
      console.log('[useImageLoader] metadata:', meta);

      setLoader(data);
      setMetadata(meta);
      setLoadingProgress('');
      return { data, metadata: meta };
    } catch (err) {
      console.error('[useImageLoader] loadOmeTiff FAILED:', err);
      console.error('[useImageLoader] error stack:', err.stack);
      setError(err.message || 'Failed to load image');
      setLoader(null);
      setMetadata(null);
      setLoadingProgress('');
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  return { loader, metadata, isLoading, error, loadingProgress, loadImage };
}
