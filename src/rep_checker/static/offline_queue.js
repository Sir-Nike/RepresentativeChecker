/* Client-side proof image compression + IndexedDB offline submission queue */
(function (globalScope) {
  const DB_NAME = "repchecker-offline-v1";
  const STORE_NAME = "pending_claims";

  function openQueueDb() {
    return new Promise((resolve, reject) => {
      if (!("indexedDB" in globalScope)) {
        reject(new Error("IndexedDB not supported"));
        return;
      }
      const req = globalScope.indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME, { keyPath: "id", autoIncrement: true });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error("Could not open offline queue"));
    });
  }

  async function withStore(mode, fn) {
    const db = await openQueueDb();
    return new Promise((resolve, reject) => {
      let settled = false;
      const finish = (cb, value) => {
        if (settled) return;
        settled = true;
        try {
          db.close();
        } catch {
          // Ignore close errors if connection is already closing
        }
        cb(value);
      };
      try {
        const tx = db.transaction(STORE_NAME, mode);
        const store = tx.objectStore(STORE_NAME);
        const result = fn(store);
        tx.oncomplete = () =>
          finish(resolve, result && "result" in result ? result.result : result);
        tx.onerror = () =>
          finish(reject, tx.error || new Error("Offline queue transaction failed"));
        tx.onabort = () =>
          finish(reject, tx.error || new Error("Offline queue transaction aborted"));
      } catch (err) {
        finish(reject, err);
      }
    });
  }

  async function enqueueClaim(payload, proofFile) {
    const proofBuffer = proofFile ? await proofFile.arrayBuffer() : null;
    return withStore("readwrite", (store) =>
      store.add({
        ...payload,
        proof_buffer: proofBuffer,
        proof_name: proofFile ? proofFile.name : payload.proof_name || "proof.jpg",
        proof_type: proofFile ? proofFile.type : payload.proof_type || "image/jpeg",
        queued_at: new Date().toISOString(),
      })
    );
  }

  async function listQueuedClaims(repId) {
    if (!("indexedDB" in globalScope)) return [];
    try {
      const all = (await withStore("readonly", (store) => store.getAll())) || [];
      return repId == null ? all : all.filter((item) => item.rep_id === repId);
    } catch {
      return [];
    }
  }

  async function removeQueuedClaim(id) {
    return withStore("readwrite", (store) => store.delete(id));
  }

  async function countQueuedClaims(repId) {
    const items = await listQueuedClaims(repId);
    return items.length;
  }

  async function compressImageIfNeeded(file, options = {}) {
    if (!file || !file.type) return file;
    const compressible = new Set(["image/jpeg", "image/png", "image/webp"]);
    const minBytes = options.minBytes ?? 200 * 1024;
    if (!compressible.has(file.type) || file.size <= minBytes) {
      return file;
    }
    if (typeof document === "undefined" || typeof createImageBitmap !== "function") {
      return file;
    }

    const maxDim = options.maxDimension ?? 1400;
    const quality = options.quality ?? 0.82;
    let bitmap;
    try {
      bitmap = await createImageBitmap(file);
      const scale = Math.min(1, maxDim / Math.max(bitmap.width, bitmap.height));
      const targetW = Math.max(1, Math.round(bitmap.width * scale));
      const targetH = Math.max(1, Math.round(bitmap.height * scale));
      const canvas = document.createElement("canvas");
      canvas.width = targetW;
      canvas.height = targetH;
      const ctx = canvas.getContext("2d");
      if (!ctx) return file;
      ctx.drawImage(bitmap, 0, 0, targetW, targetH);

      const blob = await new Promise((resolve) =>
        canvas.toBlob(resolve, "image/jpeg", quality)
      );
      if (!blob || blob.size >= file.size) {
        return file;
      }
      const baseName = (file.name || "proof").replace(/\.[^.]+$/, "");
      return new File([blob], `${baseName}.jpg`, {
        type: "image/jpeg",
        lastModified: Date.now(),
      });
    } catch {
      return file;
    } finally {
      if (bitmap && typeof bitmap.close === "function") {
        bitmap.close();
      }
    }
  }

  globalScope.RepOffline = {
    enqueueClaim,
    listQueuedClaims,
    removeQueuedClaim,
    countQueuedClaims,
    compressImageIfNeeded,
  };
})(typeof window !== "undefined" ? window : globalThis);
