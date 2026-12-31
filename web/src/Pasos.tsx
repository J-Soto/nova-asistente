import type { Evidencia, Paso, RespuestaTurno } from './api';
import { fecha, nombreDe, plazoTexto, seccionCorta } from './etiquetas';

const HERRAMIENTAS: Record<string, string> = {
  buscar_documentos: 'Buscó en documentos',
  consultar_condiciones: 'Consultó las condiciones',
  consultar_pedido: 'Consultó el pedido',
  proponer_caso: 'Preparó un borrador',
  buscar_candidatos_cliente: 'Buscó clientes',
  derivar: 'Recomendó derivar',
};

const ARGUMENTOS: [string, string, ((v: unknown) => string)?][] = [
  ['consulta', 'Consulta'],
  ['texto', 'Texto'],
  ['accion', 'Acción', nombreDe],
  ['tipo', 'Tipo', nombreDe],
  ['tema', 'Tema', nombreDe],
  ['sku', 'Producto'],
  ['id_pedido', 'Pedido'],
  ['id_caso', 'Caso'],
  ['motivo', 'Motivo'],
];

type Datos = Record<string, unknown>;
const objeto = (v: unknown): Datos => (v && typeof v === 'object' ? (v as Datos) : {});
const lista = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const cuantos = (n: number, uno: string, varios: string) => `${n} ${n === 1 ? uno : varios}`;

function resumen(paso: Paso): string {
  const r = objeto(paso.resultado);
  if (r.error) return `El sistema no lo permitió: ${nombreDe(r.error)}`;
  switch (paso.herramienta) {
    case 'buscar_documentos': {
      const [primero, ...resto] = lista<Evidencia>(r.evidencias);
      if (!primero) return 'Sin fragmentos';
      return `${cuantos(resto.length + 1, 'fragmento', 'fragmentos')} · primero: ${[primero.titulo, seccionCorta(primero.seccion)].filter(Boolean).join(', ')}`;
    }
    case 'consultar_condiciones': {
      const regla = objeto(r.regla);
      if (regla.manda === 'exclusion_cadena_frio') return 'Manda la exclusión por cadena de frío';
      if (regla.manda !== 'contrato' && regla.manda !== 'politica') return 'Sin conclusión: derivar';
      const quien = regla.manda === 'contrato' ? 'el contrato' : 'la política general';
      return `Manda ${quien}: ${plazoTexto(regla.plazo, regla.unidad)}`;
    }
    case 'consultar_pedido': {
      const p = objeto(r.pedido);
      const cuando = p.fecha_entrega_real ? ` el ${fecha(p.fecha_entrega_real)}` : '';
      return `${String(p.id_pedido)}: ${nombreDe(p.estatus).toLowerCase()}${cuando}`;
    }
    case 'proponer_caso': {
      const b = objeto(r.borrador);
      const parecidos = lista(b.parecidos).length;
      return `Borrador de ${nombreDe(b.tipo).toLowerCase()}, sin enviar · ${cuantos(parecidos, 'caso parecido', 'casos parecidos')}`;
    }
    case 'buscar_candidatos_cliente':
      return cuantos(lista(r.candidatos).length, 'cliente', 'clientes');
    case 'derivar':
      return 'Recomienda pasarla a una persona. El asistente no la transfiere';
    default:
      return 'Ver datos';
  }
}

function Posiciones({ fragmentos }: { fragmentos: Evidencia[] }) {
  const puesto = (v: unknown) => (typeof v === 'number' ? v : 'no sale');
  return (
    <table className="posiciones">
      <caption>Búsqueda combinada: puesto por texto y por vector, y términos en común</caption>
      <thead>
        <tr>
          <th scope="col">Fragmento</th>
          <th scope="col">Texto</th>
          <th scope="col">Vector</th>
          <th scope="col">Términos</th>
        </tr>
      </thead>
      <tbody>
        {fragmentos.map((f) => (
          <tr key={f.id}>
            <th scope="row" title={f.id}>
              {[f.titulo, seccionCorta(f.seccion)].filter(Boolean).join(', ')}
            </th>
            <td>{puesto(f.posiciones?.texto)}</td>
            <td>{puesto(f.posiciones?.vector)}</td>
            <td>{typeof f.posiciones?.terminos === 'number' ? f.posiciones.terminos : 0}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PasoHecho({ paso }: { paso: Paso }) {
  const args = ARGUMENTOS.flatMap(([clave, nombre, formato]) => {
    const v = paso.argumentos[clave];
    return v ? [[nombre, formato ? formato(v) : String(v)] as const] : [];
  });
  const fragmentos =
    paso.herramienta === 'buscar_documentos' ? lista<Evidencia>(objeto(paso.resultado).evidencias) : [];
  return (
    <li>
      <strong>
        {objeto(paso.resultado).error ? 'Intento rechazado: ' : ''}
        {HERRAMIENTAS[paso.herramienta] ?? nombreDe(paso.herramienta)}
      </strong>{' '}
      <span className="tenue">{paso.ms} ms</span>
      {args.map(([nombre, valor]) => (
        <div key={nombre} className="argumento">
          <span className="tenue">{nombre}:</span> {valor}
        </div>
      ))}
      <p className="resumen">{resumen(paso)}</p>
      <details>
        <summary>Ver datos</summary>
        {fragmentos.length > 0 && <Posiciones fragmentos={fragmentos} />}
        <pre className="json">
          {JSON.stringify({ argumentos: paso.argumentos, resultado: paso.resultado }, null, 2)}
        </pre>
      </details>
    </li>
  );
}

const segundos = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

export function Pasos({ r, verAuditoria }: { r: RespuestaTurno; verAuditoria?: (traza: string) => void }) {
  const hechos = [
    ...new Set(
      r.pasos
        .filter((p) => !objeto(p.resultado).error)
        .map((p) => HERRAMIENTAS[p.herramienta] ?? nombreDe(p.herramienta)),
    ),
  ];
  return (
    <details className="pasos">
      <summary>
        {hechos.length
          ? hechos.join(', ').replace(/, (\p{Lu})/gu, (_, letra: string) => `, ${letra.toLowerCase()}`)
          : 'Revisó la consulta'}
        {r.ms >= 100 && ` en ${segundos(r.ms)}`}
      </summary>
      {r.pasos.length > 0 && (
        <ol>
          {r.pasos.map((p, i) => (
            <PasoHecho key={`${r.traza}-${i}`} paso={p} />
          ))}
        </ol>
      )}
      {r.modo === 'ia' && (
        <p className="tenue">
          La IA leyó {r.tokens.entrada} tokens y escribió {r.tokens.salida}.
        </p>
      )}
      {verAuditoria && (
        <button type="button" className="enlace" onClick={() => verAuditoria(r.traza)}>
          Ver la auditoría de esta consulta
        </button>
      )}
    </details>
  );
}
