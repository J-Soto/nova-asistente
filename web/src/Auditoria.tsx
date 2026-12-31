import { useEffect, useState, type FormEvent } from 'react';
import { api, type EventoAuditoria } from './api';
import type { Traza } from './Asistente';
import { Id, nombreDe } from './etiquetas';
import { Cargando, Fallo, legible, momento, useCarga, useTarea } from './ui';

const ACTORES: Record<string, string> = { persona: 'Persona', ia: 'IA', sistema: 'Sistema' };
const CAMPOS: Record<string, string> = {
  descripcion: 'la descripción',
  tipo: 'el tipo',
  id_pedido: 'el pedido',
  estatus: 'el estatus',
};
const HERRAMIENTAS: Record<string, string> = {
  buscar_documentos: 'La IA buscó en documentos',
  consultar_condiciones: 'La IA consultó las condiciones',
  consultar_pedido: 'La IA consultó el pedido',
  proponer_caso: 'La IA terminó de preparar el borrador',
  buscar_candidatos_cliente: 'La IA buscó clientes',
  derivar: 'La IA recomendó derivar la consulta',
};

type Cambios = Record<string, { antes: unknown; despues: unknown }>;

function frase(e: EventoAuditoria, nombre: string): string {
  const d = e.detalle ?? {};
  switch (e.evento) {
    case 'turno_asistente':
      return `${nombre} consultó y el asistente respondió`;
    case 'herramienta_asistente':
      return (HERRAMIENTAS[String(d.herramienta)] ?? 'La IA usó una herramienta').replace(
        'La IA',
        e.solicitado_por === 'sistema' ? 'El sistema' : 'La IA',
      );
    case 'borrador_propuesto':
      return 'Se creó un borrador, sin enviar';
    case 'borrador_editado': {
      const campos = Object.keys((d.diferencias ?? {}) as Cambios).map((c) => CAMPOS[c] ?? nombreDe(c));
      return `${nombre} editó ${campos.join(' y ') || 'el borrador'}`;
    }
    case 'caso_confirmado':
      return `${nombre} confirmó`;
    case 'envio_crm':
      return 'Se envió al CRM';
    case 'caso_resultado':
      if (d.estado === 'creado') return `El CRM confirmó el caso${d.id_caso ? `: ${String(d.id_caso)}` : ''}`;
      if (d.estado === 'incierto') return 'Sin respuesta: estado incierto';
      return 'El CRM no guardó el caso';
    case 'caso_conciliado':
      if (d.resultado === 'sigue_incierto') return 'Conciliación sin resultado: sigue incierto';
      return `Conciliado${d.id_caso ? `: ${String(d.id_caso)}` : ''}`;
    case 'caso_fallido':
      return d.causa === 'vencido' ? 'El borrador venció' : 'El caso no se guardó';
    case 'modelo_no_disponible':
      return 'El modelo no respondió';
    case 'acceso_denegado_o_inexistente':
      return 'Acceso denegado o dato inexistente';
    default:
      return nombreDe(e.evento);
  }
}

const actorDe = (e: EventoAuditoria) =>
  e.evento === 'turno_asistente' || e.evento === 'herramienta_asistente' ? e.solicitado_por : e.ejecutado_por;

export interface Operacion {
  claves: string[];
  casos: string[];
}

function LineaDeTiempo({
  traza,
  nombre,
  alCargar,
}: {
  traza: string;
  nombre: string;
  alCargar: (o: Operacion) => void;
}) {
  const { dato, error, cargando, recargar } = useCarga(() => api.auditoria(traza), [traza]);
  const [copiado, setCopiado] = useState<'' | 'si' | 'no'>('');
  const copiar = async () => {
    try {
      await navigator.clipboard.writeText(traza);
      setCopiado('si');
    } catch {
      setCopiado('no');
    }
    setTimeout(() => setCopiado(''), 4000);
  };
  useEffect(() => {
    const valores = (clave: string) =>
      (dato ?? []).flatMap((e) => (e.detalle?.[clave] ? [String(e.detalle[clave])] : []));
    // Un caso nuevo se reconoce por su clave; el número solo sirve al actualizar uno que ya existía.
    const actualiza = (dato ?? []).some((e) => e.detalle?.accion === 'actualizar');
    alCargar({ claves: valores('id_operacion'), casos: actualiza ? valores('id_caso') : [] });
  }, [dato, alCargar]);
  return (
    <>
      <div className="barra">
        <span className="tenue">
          Código de la consulta: <code>{traza}</code>. Horas de México.
        </span>
        <span className="acciones">
          <button type="button" onClick={() => void copiar()}>
            {copiado === 'si' ? 'Copiado' : 'Copiar código'}
          </button>
          <button type="button" onClick={recargar}>
            Actualizar
          </button>
        </span>
      </div>
      {copiado === 'no' && <p role="status">El navegador no permitió copiar. Selecciona el código y cópialo a mano.</p>}
      {cargando && <Cargando />}
      <Fallo mensaje={error} reintentar={recargar} />
      {!cargando && !error && dato?.length === 0 && <p>No hay una consulta tuya con ese código.</p>}
      <ol className="linea">
        {dato?.map((e, i) => {
          const actor = actorDe(e);
          return (
            <li key={e.id_evento ?? i}>
              <time className="tenue">{momento(e.momento)}</time>
              <span>
                <span className={`etiqueta actor-${actor}`}>{ACTORES[actor] ?? nombreDe(actor)}</span>{' '}
                <strong>{frase(e, nombre)}</strong>
              </span>
              {e.evento === 'borrador_editado' &&
                Object.entries((e.detalle?.diferencias ?? {}) as Cambios).map(([campo, c]) => (
                  <dl key={campo} className="cambio">
                    <div>
                      <dt>Antes</dt>
                      <dd>{campo === 'tipo' ? nombreDe(c.antes) : legible(c.antes)}</dd>
                    </div>
                    <div>
                      <dt>Después</dt>
                      <dd>{campo === 'tipo' ? nombreDe(c.despues) : legible(c.despues)}</dd>
                    </div>
                  </dl>
                ))}
              <details>
                <summary>Detalle técnico</summary>
                <pre className="json">
                  {JSON.stringify(
                    {
                      evento: e.evento,
                      solicitado_por: e.solicitado_por,
                      ejecutado_por: e.ejecutado_por,
                      ...e.detalle,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
            </li>
          );
        })}
      </ol>
    </>
  );
}

function CasosCrm({
  alReiniciar,
  puedeReiniciar,
  operacion,
}: {
  alReiniciar: () => void;
  puedeReiniciar: boolean;
  operacion: Operacion;
}) {
  const { dato, error, cargando, recargar } = useCarga(() => api.casosCrm(), []);
  const [seguro, setSeguro] = useState(false);
  const tarea = useTarea();
  return (
    <section className="panel" tabIndex={-1} aria-label="Casos en el CRM">
      <div className="barra">
        <h2>Casos guardados en el CRM</h2>
        <button type="button" onClick={recargar}>
          Actualizar
        </button>
      </div>
      <p className="tenue">
        {dato && `${dato.length === 1 ? 'Hay 1 caso' : `Hay ${dato.length} casos`} de los clientes de tu región. `}Si la
        consulta elegida creó uno, aparece marcado.
      </p>
      {cargando && <Cargando />}
      <Fallo mensaje={error} reintentar={recargar} />
      {dato && (
        <div className="desplaza">
          <table>
            <thead>
              <tr>
                {['Caso', 'Clave de envío', 'Cliente', 'Pedido', 'Tipo', 'Estatus', 'Descripción'].map((t) => (
                  <th key={t} scope="col">
                    {t}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {dato.map((c, i) => {
                const propio =
                  (!!c.id_externo && operacion.claves.includes(c.id_externo)) ||
                  (!!c.id_caso && operacion.casos.includes(c.id_caso));
                return (
                  <tr key={c.id_caso ?? i} className={propio ? 'resaltado' : undefined}>
                    <th scope="row" className="codigo">
                      {c.id_caso}
                      {propio && <span className="marca">Esta consulta</span>}
                    </th>
                    <td className="codigo">
                      {!c.id_externo ? (
                        'sin clave'
                      ) : c.id_externo.startsWith('seed-') ? (
                        'ejemplo inicial'
                      ) : (
                        <Id valor={c.id_externo} />
                      )}
                    </td>
                    <td>{c.razon_social ?? c.id_cuenta ?? c.id_cliente}</td>
                    <td className="codigo">{c.id_pedido ?? ''}</td>
                    <td>{nombreDe(c.tipo)}</td>
                    <td>{nombreDe(c.estatus)}</td>
                    <td>{c.descripcion}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {puedeReiniciar && (
        <div className="acciones">
          <label className="casilla">
            <input type="checkbox" checked={seguro} onChange={(e) => setSeguro(e.target.checked)} />
            Borrar las conversaciones y los casos creados en la demo
          </label>
          <button
            type="button"
            disabled={!seguro || tarea.ocupado}
            onClick={() =>
              tarea.correr(async () => {
                await api.reiniciarDemo();
                setSeguro(false);
                recargar();
                alReiniciar();
              })
            }
          >
            Empezar de cero
          </button>
        </div>
      )}
      <Fallo mensaje={tarea.error} />
    </section>
  );
}

const SIN_OPERACION: Operacion = { claves: [], casos: [] };

export function Auditoria(props: {
  nombre: string;
  trazas: Traza[];
  traza: string | null;
  elegir: (traza: string) => void;
  puedeReiniciar: boolean;
  alReiniciar: () => void;
}) {
  const [manual, setManual] = useState('');
  const [aviso, setAviso] = useState<string | null>(null);
  const [operacion, setOperacion] = useState<Operacion>(SIN_OPERACION);
  const buscar = (e: FormEvent) => {
    e.preventDefault();
    const codigo = manual.trim();
    const completo = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(codigo);
    setAviso(completo ? null : 'Ese código no está completo. Usa «Copiar código» en la consulta que quieras guardar.');
    if (completo) props.elegir(codigo);
  };
  return (
    <div className="auditoria">
      <section className="panel" tabIndex={-1} aria-label="Línea de tiempo">
        <h2>Qué pasó en cada consulta</h2>
        <p className="tenue">
          {props.trazas.length
            ? 'Elige una para ver, paso a paso, qué hizo la IA, qué hizo la persona y qué hizo el sistema.'
            : 'Haz una pregunta en Asistente y aquí verás, paso a paso, quién hizo qué.'}
        </p>
        <ul className="lista">
          {props.trazas.map((t) => (
            <li key={t.traza}>
              <button
                type="button"
                aria-pressed={t.traza === props.traza}
                onClick={() => (setAviso(null), props.elegir(t.traza))}
              >
                {t.pregunta}
              </button>
            </li>
          ))}
        </ul>
        {props.traza && (
          <LineaDeTiempo key={props.traza} traza={props.traza} nombre={props.nombre} alCargar={setOperacion} />
        )}
        <details className="otra">
          <summary>Buscar una consulta anterior</summary>
          <form className="barra" onSubmit={buscar}>
            <label>
              Código completo de la consulta
              <input
                value={manual}
                onChange={(e) => (setManual(e.target.value), setAviso(null))}
                placeholder="Pega aquí el código copiado"
              />
            </label>
            <button type="submit">Buscar</button>
          </form>
          <Fallo mensaje={aviso} />
        </details>
      </section>
      <CasosCrm
        operacion={props.traza ? operacion : SIN_OPERACION}
        puedeReiniciar={props.puedeReiniciar}
        alReiniciar={props.alReiniciar}
      />
    </div>
  );
}
