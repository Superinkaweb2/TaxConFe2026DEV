import { Suspense } from "react";
import RevisionArchivosClient from "./RevisionArchivosClient";

export default function RevisionArchivosPage() {
  return (
    <Suspense fallback={<div>Cargando revisión de archivos…</div>}>
      <RevisionArchivosClient />
    </Suspense>
  );
}
