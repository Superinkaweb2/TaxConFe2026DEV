type BrandTextProps = {
  className?: string;
};

/**
 * Nombre comercial visible. Es solo texto: la marca no depende de una imagen.
 * Los identificadores técnicos internos (BD, roles, variables) conservan "chullpi".
 */
export function BrandText({ className = "" }: BrandTextProps) {
  return (
    <span className={`font-semibold tracking-tight ${className}`.trim()}>
      Tax con Fe
    </span>
  );
}
