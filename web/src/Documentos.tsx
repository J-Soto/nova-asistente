import { useRef, useState, type ReactNode } from 'react';
import { api, type Registro } from './api';
import { Parametros } from './Cita';
import { Id, nombreDe } from './etiquetas';
import { Cargando, Fallo, Imagen, legible, momento, useCarga, useTarea } from './ui';

const registros = (v: unknown): Registro[] => (Array.isArray(v) ? (v as Registro[]) : []);
const objeto = (v: unknown): Registro => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Registro) : {});
const ETAPAS: [string, string][] = [
  ['original', 'Original'],
  ['paginas', 'Páginas'],
  ['extraccion', 'Extracción'],
  ['fragmentos', 'Fragmentos'],
  ['publicacion', 'Publicación'],
];
const CONTEOS: Record<string, string> = { pedidos: 'Pedidos', clientes: 'Clientes', productos: 'Productos' };

const porcentaje = (v: unknown) => (typeof v === 'number' ? `${Math.round(v * 100)}\u00a0%` : 'sin dato');

function tablaDeTexto(texto: string): string[][] {
  return texto
    .split('\n')
    .filter((l) => l.includes(' | '))
    .map((l) => l.split(' | '));
}

function Tabla({ tabla }: { tabla: unknown }) {
  const filas = Array.isArray(tabla) ? tabla : (objeto(tabla).filas as unknown[] | undefined);
  if (!Array.isArray(filas) || filas.length === 0) return null;
  const [titulos, ...cuerpo] = filas.map((f) => (Array.isArray(f) ? f : Object.values(objeto(f))));
  return (
    <div className="desplaza">
      <table>
        <caption>Tabla extraída</caption>
        <thead>
          <tr>
            {titulos.map((c, j) => (
              <th key={j} scope="col">
                {legible(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {cuerpo.map((fila, i) => (
            <tr key={i}>
              {fila.map((c, j) => (
                <td key={j}>{legible(c)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Pagina({ id, pagina, fragmentos }: { id: string; pagina: Registro; fragmentos: Registro[] }) {
  const detalle = objeto(pagina.detalle);
  const deTexto = fragmentos.map((f) => tablaDeTexto(String(f.texto ?? ''))).filter((t) => t.length > 0);
  const tablas: unknown[] = deTexto.length ? deTexto : [pagina.tabla ?? detalle.tabla];
  const alt = `Página ${legible(pagina.numero)}`;
  const dudas = registros(detalle.dudas);
  const cambios = new Map<string, number>();
  for (const n of registros(detalle.normalizaciones)) {
    const clave = `${String(n.antes).trim()} → ${String(n.despues).trim()}`;
    cambios.set(clave, (cambios.get(clave) ?? 0) + 1);
  }
  const imagen = String(pagina.url_imagen ?? pagina.imagen ?? '');
  return (
    <article className="pagina">
      <h4>
        {alt} · {pagina.metodo === 'ocr' ? 'OCR' : 'texto del PDF'} · confianza {porcentaje(pagina.confianza)}
      </h4>
      <div className="lado-a-lado">
        <div>
          <Imagen
            ruta={imagen.startsWith('/api/') ? imagen : api.rutaImagenPagina(id, Number(pagina.numero))}
            alt={alt}
          />
        </div>
        <pre className="literal">{String(pagina.texto ?? '')}</pre>
      </div>
      {tablas.map((t, i) => (
        <Tabla key={i} tabla={t} />
      ))}
      {cambios.size > 0 && (
        <div>
          <h4>Normalizaciones del OCR</h4>
          <ul className="cambios">
            {[...cambios].map(([cambio, veces]) => (
              <li key={cambio}>
                <code>{cambio}</code>
                {veces > 1 && <span className="tenue"> ({veces} veces)</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {dudas.length > 0 && (
        <div className="aviso aviso-alerta bloque">
          Cifras para revisar:
          <ul>
            {dudas.map((d, i) => (
              <li key={i}>
                {legible(d.texto)} (confianza {porcentaje(d.confianza)})
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}

function Detalle({ id }: { id: string }) {
  const { dato, error, cargando, recargar } = useCarga(() => api.documento(id), [id]);
  const tarea = useTarea();
  const [aviso, setAviso] = useState<string | null>(null);
  const [lectura, setLectura] = useState(0);
  if (cargando && !dato) return <Cargando />;
  if (!dato) return <Fallo mensaje={error} reintentar={recargar} />;

  const documento = objeto(dato.documento);
  const version = objeto(dato.version);
  const paginas = registros(dato.paginas);
  const fragmentos = registros(dato.fragmentos);
  const confianzas = paginas.map((p) => p.confianza).filter((c): c is number => typeof c === 'number');
  const conOcr = paginas.filter((p) => p.metodo === 'ocr').length;
  const huella = version.huella ? <Id valor={String(version.huella)} /> : 'sin dato';
  const resumen: Record<string, ReactNode> = {
    original: <>Código del archivo {huella}</>,
    paginas: `${paginas.length} en total, ${conOcr} con OCR`,
    extraccion: `Página peor leída: ${confianzas.length ? porcentaje(Math.min(...confianzas)) : 'sin dato'} de confianza`,
    fragmentos: `${fragmentos.length} partes para buscar`,
    publicacion: version.vigente === true ? `Versión ${legible(version.version)} vigente` : 'Sin versión vigente',
  };

  return (
    <div className="detalle">
      <header className="barra">
        <h2>{String(documento.titulo ?? dato.titulo ?? id)}</h2>
        <button
          type="button"
          disabled={tarea.ocupado}
          onClick={() =>
            tarea.correr(async () => {
              setAviso(null);
              const r = await api.reprocesar(id);
              setLectura((n) => n + 1);
              setAviso(
                r.estado === 'sin_cambios'
                  ? 'El archivo es el mismo (mismo código): no se repitió el OCR ni se duplicó ningún fragmento.'
                  : `Se leyó de nuevo y se publicó completo: ${r.paginas ?? 0} páginas.`,
              );
              recargar();
            })
          }
        >
          {tarea.ocupado ? 'Procesando…' : 'Procesar de nuevo'}
        </button>
      </header>
      <Fallo mensaje={tarea.error} />
      {aviso && <p role="status">{aviso}</p>}
      <p className="tenue">
        {[id, documento.tipo && nombreDe(documento.tipo), documento.sku && `producto ${String(documento.sku)}`]
          .filter(Boolean)
          .join(' · ')}
      </p>
      <ol className="etapas" aria-label="Recorrido del documento">
        {ETAPAS.map(([clave, nombre], i) => (
          <li key={clave}>
            <h3>
              {i + 1}. {nombre}
            </h3>
            <p>{resumen[clave]}</p>
          </li>
        ))}
      </ol>
      <h3>Páginas: original y texto extraído</h3>
      {paginas.length === 0 && <p className="tenue">Sin páginas en la respuesta.</p>}
      {paginas.map((p, i) => (
        <Pagina
          key={`${lectura}-${i}`}
          id={id}
          pagina={p}
          fragmentos={fragmentos.filter((f) => f.pagina === p.numero)}
        />
      ))}
      <h3>Fragmentos que usa la búsqueda ({fragmentos.length})</h3>
      <ul className="fragmentos">
        {fragmentos.map((f, i) => (
          <li key={i} className="tarjeta">
            <p className="tenue">
              Página {legible(f.pagina)}
              {f.seccion ? ` · ${String(f.seccion)}` : ''}
            </p>
            <Parametros datos={{ ...objeto(f.parametros), tema: documento.tipo === 'politica' ? f.tema : undefined }} />
            <pre className="literal">{String(f.texto ?? '')}</pre>
          </li>
        ))}
      </ul>
    </div>
  );
}

function LoteErp() {
  const { dato, error, cargando, recargar } = useCarga(() => api.erp(), []);
  const lote = objeto(dato?.lote ?? dato);
  return (
    <section className="tarjeta" aria-label="Lote del ERP">
      <header>
        <h3>Última copia del ERP</h3>
        <button type="button" onClick={recargar}>
          Actualizar
        </button>
      </header>
      {cargando && <Cargando />}
      <Fallo mensaje={error} />
      {dato && (
        <>
          <p>
            Datos hasta: <strong>{momento(lote.corte_origen)}</strong>
            <br />
            Cargada: {momento(lote.cargado_en)}
            <br />
            <span className="tenue">Hora de México. Totales de todas las regiones.</span>
          </p>
          <dl className="datos">
            {Object.entries(objeto(lote.conteos)).map(([k, v]) => (
              <div key={k}>
                <dt>{CONTEOS[k] ?? nombreDe(k)}</dt>
                <dd>{legible(v)}</dd>
              </div>
            ))}
          </dl>
        </>
      )}
    </section>
  );
}

export function Documentos({ perfil }: { perfil: { rol: string } }) {
  const [marcado, setMarcado] = useState<string | null>(null);
  const detalle = useRef<HTMLDivElement>(null);
  const abrir = (id: string) => {
    setMarcado(id);
    detalle.current?.scrollTo(0, 0);
    if (window.matchMedia('(max-width: 860px)').matches)
      requestAnimationFrame(() => detalle.current?.scrollIntoView({ block: 'start' }));
  };
  const { dato, error, cargando, recargar } = useCarga(() => api.documentos(), []);
  const elegido = marcado ?? (dato?.[0] ? String(dato[0].id_documento) : null);
  if (perfil.rol !== 'agente') return <p className="vacio">Esta vista es solo para agentes.</p>;
  return (
    <div className="documentos">
      <div className="panel" tabIndex={-1}>
        <h2>Documentos</h2>
        <p className="tenue">
          Cómo se leyeron las fichas y políticas. Los contratos no están en esta lista: se abren desde la cita de una
          respuesta, con la llamada verificada.
        </p>
        {cargando && <Cargando />}
        <Fallo mensaje={error} reintentar={recargar} />
        {!cargando && !error && dato?.length === 0 && <p>No hay documentos publicados.</p>}
        <ul className="lista">
          {dato
            ?.filter((d, i) => dato.findIndex((o) => o.id_documento === d.id_documento) === i)
            .map((d) => {
              const id = String(d.id_documento);
              return (
                <li key={id}>
                  <button type="button" aria-pressed={id === elegido} onClick={() => abrir(id)}>
                    <strong>{String(d.titulo ?? id)}</strong>
                    <span className="tenue">
                      {[id, d.version != null && `versión ${String(d.version)}`].filter(Boolean).join(', ')}
                    </span>
                  </button>
                </li>
              );
            })}
        </ul>
        <LoteErp />
      </div>
      <div className="panel" ref={detalle} tabIndex={-1}>
        {elegido && <Detalle key={elegido} id={elegido} />}
      </div>
    </div>
  );
}
