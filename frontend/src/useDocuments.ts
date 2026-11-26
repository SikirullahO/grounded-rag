import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type DocumentInfo } from "./api";

const POLL_MS = 2500;

export const ACCEPTED_TYPES = ".pdf,.docx,.html,.htm,.md,.markdown,.txt";
export const TYPE_LABEL = "PDF, DOCX, HTML, Markdown or text";

export interface UploadResult {
  uploaded: DocumentInfo[];
  errors: string[];
  notes: string[];
}

export function isProcessing(doc: DocumentInfo): boolean {
  return doc.status === "pending" || doc.status === "processing";
}

export function useDocuments(maxUploadMb: number, onUploaded?: () => void) {
  const [documents, setDocuments] = useState<DocumentInfo[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setDocuments(await api.documents());
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : "Could not load documents.");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const busy = documents.some(isProcessing);
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [busy, refresh]);

  const upload = useCallback(
    async (files: File[]): Promise<UploadResult> => {
      const result: UploadResult = { uploaded: [], errors: [], notes: [] };
      if (!files.length) return result;
      setUploading(true);
      for (const file of files) {
        if (file.size > maxUploadMb * 1024 * 1024) {
          result.errors.push(`${file.name} is larger than ${maxUploadMb} MB.`);
          continue;
        }
        try {
          const doc = await api.upload(file);
          result.uploaded.push(doc);
          if (doc.already_uploaded) {
            result.notes.push(
              doc.status === "pending"
                ? `${file.name} was uploaded before and failed; processing it again.`
                : `${file.name} is already uploaded as "${doc.title || doc.filename}".`,
            );
          }
        } catch (err) {
          result.errors.push(`${file.name}: ${err instanceof ApiError ? err.message : "upload failed."}`);
        }
      }
      setUploading(false);
      await refresh();
      if (result.uploaded.length) onUploaded?.();
      return result;
    },
    [maxUploadMb, onUploaded, refresh],
  );

  const remove = useCallback(
    async (id: string): Promise<string | null> => {
      try {
        await api.deleteDocument(id);
        await refresh();
        return null;
      } catch (err) {
        return err instanceof ApiError ? err.message : "Delete failed.";
      }
    },
    [refresh],
  );

  const reprocess = useCallback(
    async (id: string): Promise<string | null> => {
      try {
        await api.reprocessDocument(id);
        await refresh();
        return null;
      } catch (err) {
        return err instanceof ApiError ? err.message : "Could not reprocess the document.";
      }
    },
    [refresh],
  );

  return { documents, loadError, uploading, upload, remove, reprocess, refresh };
}

export type DocumentsState = ReturnType<typeof useDocuments>;
