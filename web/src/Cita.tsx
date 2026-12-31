import { useEffect, useRef } from 'react';
import { api, type Evidencia } from './api';
import { nombreDe, plazoTexto, seccionCorta } from './etiquetas';
import { Cargando, Fallo, Imagen, legible, useCarga } from './ui';

export function etiquetaCita(e: Evidencia): string {
  if (e.id.startsWith('PED:')) return `Pedido ${e.id.slice('PED:'.length)}`;
  return [e.titulo, seccionCorta(e.seccion), e.pagina ? `pág. ${e.pagina}` : null].filter(Boolean).join(', ');
}

const CLAVES: Record<string, string> = {
  tema: 'Tema',
  plazo: 'Plazo',
  desde: 'Se cuenta desde',
  revisar: 'Revisar cifras',
};

export function Parametros({ datos }: { datos: Record<string, unknown> }) {
  const filas = Object.entries(datos).flatMap(([clave, v]) => {
    if (!CLAVES[clave] || v === undefined || (clave === 'revisar' && v !== true)) return [];
    const valor = clave === 'plazo' ? plazoTexto(v, datos.unidad) : typeof v === 'string' ? nombreDe(v) : legible(v);
    return [[CLAVES[clave], valor] as const];
  });
  if (filas.length === 0) return null;
  return (
    <dl className="datos">
      {filas.map(([nombre, valor]) => (
        <div key={nombre}>
          <dt>{nombre}</dt>
          <dd>{valor}</dd>
        </div>
      ))}
    </dl>
  );
}

const conPagina = (e: Evidencia) => e.id.startsWith('FRG:') || e.id.startsWith('CLA:');

export function PanelCita({ id, conversacion, cerrar }: { id: string; conversacion: string; cerrar: () => void }) {
  const { dato, error, cargando, recargar } = useCarga(() => api.cita(id, conversacion), [id, conversacion]);
  const largo = (dato?.texto.length ?? 0) > 420;
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    // En pantallas angostas el panel tapa el chat: el teclado entra aquí y vuelve al cerrar.
    if (!window.matchMedia('(max-width: 640px)').matches) return;
    const antes = document.activeElement as HTMLElement | null;
    panel.current?.querySelector('button')?.focus();
    return () => antes?.focus();
  }, []);
  useEffect(() => {
    const tecla = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.querySelector('dialog[open]')) cerrar();
    };
    window.addEventListener('keydown', tecla);
    return () => window.removeEventListener('keydown', tecla);
  }, [cerrar]);
  return (
    <aside ref={panel} className="fuente" aria-labelledby="titulo-cita">
      <header>
        <h2 id="titulo-cita">{dato ? dato.titulo : 'Fuente citada'}</h2>
        <button type="button" onClick={cerrar}>
          Cerrar
        </button>
      </header>
      {cargando && <Cargando />}
      <Fallo mensaje={error} reintentar={recargar} />
      {dato && !cargando && (
        <>
          <p className="tenue">
            {[
              dato.tipo === 'contrato' ? `Cláusula ${seccionCorta(dato.seccion)}` : seccionCorta(dato.seccion),
              dato.pagina && `página ${dato.pagina}`,
              dato.version != null && `versión ${dato.version}`,
            ]
              .filter(Boolean)
              .join(', ')}
          </p>
          {!largo && <blockquote className="literal">{dato.texto}</blockquote>}
          {conPagina(dato) && (
            <Imagen ruta={api.rutaImagenCita(id, conversacion)} alt={`Página original de ${etiquetaCita(dato)}`} />
          )}
          {largo && (
            <details className="extraido">
              <summary>Ver el texto extraído</summary>
              <p>{dato.texto}</p>
            </details>
          )}
          <Parametros datos={dato.parametros ?? {}} />
        </>
      )}
    </aside>
  );
}
