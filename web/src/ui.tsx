import { useCallback, useEffect, useRef, useState } from 'react';
import { ErrorApi, pedirImagen } from './api';
import { fecha } from './etiquetas';

export const textoError = (e: unknown): string =>
  e instanceof ErrorApi ? e.message : 'Ocurrió un error inesperado en la página.';

const ZONA = 'America/Mexico_City';
const formatoHora = new Intl.DateTimeFormat('es-MX', {
  timeZone: ZONA,
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});
const formatoMomento = new Intl.DateTimeFormat('es-MX', {
  timeZone: ZONA,
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

function conFecha(valor: unknown, formato: Intl.DateTimeFormat): string {
  const fecha = new Date(String(valor ?? ''));
  return Number.isNaN(fecha.getTime()) ? 'sin dato' : formato.format(fecha);
}
export const hora = (valor: unknown) => conFecha(valor, formatoHora);
export const momento = (valor: unknown) => conFecha(valor, formatoMomento);

export const legible = (valor: unknown): string => {
  if (valor === null || valor === undefined || valor === '') return 'sin dato';
  if (typeof valor === 'boolean') return valor ? 'sí' : 'no';
  if (typeof valor === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(valor)) return fecha(valor);
  return typeof valor === 'object' ? JSON.stringify(valor) : String(valor);
};

/** Ejecuta una operación a la vez: el ref bloquea el doble envío antes de que React redibuje. */
export function useTarea() {
  const enCurso = useRef(false);
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const correr = useCallback(async (tarea: () => Promise<void>) => {
    if (enCurso.current) return;
    enCurso.current = true;
    setOcupado(true);
    setError(null);
    try {
      await tarea();
    } catch (e) {
      setError(textoError(e));
    } finally {
      enCurso.current = false;
      setOcupado(false);
    }
  }, []);
  return { ocupado, error, correr, limpiar: useCallback(() => setError(null), []) };
}

export function useCarga<T>(cargar: () => Promise<T>, dependencias: unknown[]) {
  const [dato, setDato] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cargando, setCargando] = useState(true);
  const [vez, setVez] = useState(0);
  useEffect(() => {
    let vigente = true;
    setCargando(true);
    setError(null);
    cargar()
      .then((d) => vigente && setDato(d))
      .catch((e) => {
        if (!vigente) return;
        setDato(null);
        setError(textoError(e));
      })
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [...dependencias, vez]);
  return { dato, error, cargando, recargar: () => setVez((v) => v + 1) };
}

export function Fallo({ mensaje, reintentar }: { mensaje: string | null; reintentar?: () => void }) {
  if (!mensaje) return null;
  return (
    <div className="aviso aviso-error" role="alert">
      <span>{mensaje}</span>
      {reintentar && (
        <button type="button" onClick={reintentar}>
          Reintentar
        </button>
      )}
    </div>
  );
}

export const Cargando = ({ texto = 'Cargando…' }: { texto?: string }) => (
  <p className="tenue" role="status">
    {texto}
  </p>
);

export function Imagen({ ruta, alt }: { ruta: string; alt: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [vez, setVez] = useState(0);
  useEffect(() => {
    let propia: string | null = null;
    let vigente = true;
    setUrl(null);
    setError(null);
    pedirImagen(ruta)
      .then((blob) => {
        if (!vigente) return;
        propia = URL.createObjectURL(blob);
        setUrl(propia);
      })
      .catch((e) => vigente && setError(textoError(e)));
    return () => {
      vigente = false;
      if (propia) URL.revokeObjectURL(propia);
    };
  }, [ruta, vez]);
  if (error) return <Fallo mensaje={error} reintentar={() => setVez((v) => v + 1)} />;
  return url ? <Ampliable url={url} alt={alt} /> : <Cargando texto="Cargando la página…" />;
}

export function Ampliable({ url, alt }: { url: string; alt: string }) {
  const dialogo = useRef<HTMLDialogElement>(null);
  return (
    <>
      <button
        type="button"
        className="ampliar"
        aria-label={`Ampliar: ${alt}`}
        onClick={() => dialogo.current?.showModal()}
      >
        <img className="pagina-imagen" src={url} alt={alt} />
      </button>
      <dialog
        ref={dialogo}
        className="visor"
        aria-label={alt}
        onCancel={(e) => {
          e.stopPropagation();
        }}
      >
        <button type="button" onClick={() => dialogo.current?.close()}>
          Cerrar
        </button>
        <img src={url} alt={alt} />
      </dialog>
    </>
  );
}
