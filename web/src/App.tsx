import { useEffect, useState, type FormEvent } from 'react';
import { api, fijarSesion, type Perfil, type Salud } from './api';
import { Asistente, type Traza } from './Asistente';
import { Auditoria } from './Auditoria';
import { Documentos } from './Documentos';
import { nombreDe } from './etiquetas';
import { guardar, leer, olvidar } from './memoria';
import { Cargando, Fallo, useCarga, useTarea } from './ui';

type Vista = 'asistente' | 'documentos' | 'auditoria';
const VISTAS: [Vista, string][] = [
  ['asistente', 'Asistente'],
  ['documentos', 'Documentos'],
  ['auditoria', 'Auditoría y casos'],
];

const SIN_IA: Record<string, string> = {
  clave_ausente: 'Sin IA: falta la clave del modelo',
  residencia_no_aprobada: 'Sin IA: envío de datos sin aprobar',
};

interface Sesion {
  token: string;
  perfil: Perfil;
}

function Ingreso({ alIngresar, pideCodigo }: { alIngresar: (s: Sesion) => void; pideCodigo: boolean }) {
  const { dato, error, cargando, recargar } = useCarga(() => api.perfiles(), []);
  const [actor, setActor] = useState('');
  const [codigo, setCodigo] = useState('');
  const tarea = useTarea();
  const elegido = actor || dato?.[0]?.id_actor || '';
  const ingresar = (e: FormEvent) => {
    e.preventDefault();
    if (elegido && (!pideCodigo || codigo.trim()))
      void tarea.correr(async () => alIngresar(await api.ingresar(elegido, codigo.trim())));
  };
  return (
    <form className="ingreso" onSubmit={ingresar}>
      <h1>Nova</h1>
      <p>
        Asistente para agentes de servicio al cliente. Es una demo: los datos son inventados y el ingreso corporativo
        está simulado.
      </p>
      {cargando && <Cargando />}
      <Fallo mensaje={error} reintentar={recargar} />
      <label>
        Entrar como
        <select value={elegido} disabled={tarea.ocupado} onChange={(e) => setActor(e.target.value)}>
          {dato?.map((p) => (
            <option key={p.id_actor} value={p.id_actor}>
              {p.nombre}, {p.rol === 'cliente' ? 'vista del cliente (segunda etapa)' : nombreDe(p.rol).toLowerCase()}
              {p.regiones?.length ? `, región ${p.regiones.join(' y ')}` : ''}
            </option>
          ))}
        </select>
      </label>
      {pideCodigo && (
        <label>
          Código de acceso
          <input
            type="password"
            autoComplete="off"
            value={codigo}
            disabled={tarea.ocupado}
            onChange={(e) => (setCodigo(e.target.value), tarea.limpiar())}
            placeholder="El que recibiste por correo"
          />
        </label>
      )}
      <button
        type="submit"
        className="principal"
        disabled={!elegido || tarea.ocupado || (pideCodigo && !codigo.trim())}
      >
        {tarea.ocupado ? 'Ingresando…' : 'Ingresar'}
      </button>
      <Fallo mensaje={tarea.error} />
    </form>
  );
}

export function App() {
  const { dato: salud } = useCarga(() => api.salud(), []);
  const [sesion, setSesion] = useState<Sesion | null>(() => leer<Sesion>('sesion'));
  const [aviso, setAviso] = useState<string | null>(null);
  const [vista, setVista] = useState<Vista>('asistente');
  const [trazas, setTrazas] = useState<Traza[]>(() => leer<Traza[]>('trazas') ?? []);
  useEffect(() => guardar('trazas', sesion && trazas.length ? trazas : null), [sesion, trazas]);
  const [traza, setTraza] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  const salir = (motivo: string | null) => {
    fijarSesion(null);
    olvidar();
    setSesion(null);
    setAviso(motivo);
    setTrazas([]);
    setTraza(null);
    setVista('asistente');
  };
  const vencida = () => salir('La sesión venció. Vuelve a ingresar con tu perfil.');
  if (sesion) fijarSesion(sesion.token, vencida);
  const entrar = (s: Sesion) => {
    fijarSesion(s.token, vencida);
    guardar('sesion', s);
    setAviso(null);
    setSesion(s);
  };
  const reiniciada = () => {
    guardar('conversacion', null);
    setTrazas([]);
    setTraza(null);
    setVersion((v) => v + 1);
  };
  const avisoIA = (salud: Salud | null | undefined) => {
    if (!salud) return 'Estado de IA no disponible';
    if (salud.motivo_sin_ia) return SIN_IA[salud.motivo_sin_ia] ?? 'Sin IA';
    if (salud.proveedor === 'local') return 'IA local: los datos no salen de este equipo';
    if (['openai', 'gemini', 'nvidia'].includes(salud.proveedor)) return `IA externa: ${salud.modelo}`;
    if (salud.proveedor === 'falso') return 'IA simulada para pruebas';
    return 'Estado de IA no disponible';
  };

  if (!sesion)
    return (
      <main className="puerta">
        {aviso && <Fallo mensaje={aviso} />}
        <Ingreso alIngresar={entrar} pideCodigo={salud?.requiere_codigo !== false} />
        <p className="tenue">{avisoIA(salud)}</p>
      </main>
    );

  return (
    <div className="marco">
      <aside className="lateral">
        <p className="marca-nova">Nova</p>
        <nav aria-label="Vistas">
          {VISTAS.filter(([clave]) => clave === 'asistente' || sesion.perfil.rol === 'agente').map(
            ([clave, nombre]) => (
              <button
                type="button"
                key={clave}
                aria-current={vista === clave ? 'page' : undefined}
                onClick={() => setVista(clave)}
              >
                {nombre}
              </button>
            ),
          )}
        </nav>
        <div className="pie-lateral">
          <p>Demo con datos inventados. El CRM, el ERP y el ingreso son simulados.</p>
          <p>{avisoIA(salud)}</p>
          <div className="perfil">
            <span>
              <strong>{sesion.perfil.nombre}</strong>
              <span className="tenue">
                {nombreDe(sesion.perfil.rol)}
                {sesion.perfil.regiones?.length ? `, región ${sesion.perfil.regiones.join(' y ')}` : ''}
              </span>
            </span>
            <button type="button" className="enlace" onClick={() => salir(null)}>
              Cambiar
            </button>
          </div>
        </div>
      </aside>
      <main className={vista === 'asistente' ? undefined : 'vista'}>
        <div hidden={vista !== 'asistente'}>
          <Asistente
            key={`${sesion.token}-${version}`}
            perfil={sesion.perfil}
            alResponder={(t) => {
              setTrazas((a) => (a.some((x) => x.traza === t.traza) ? a : [t, ...a]));
              setTraza(t.traza);
            }}
            verAuditoria={(t) => {
              setTraza(t);
              setVista('auditoria');
            }}
          />
        </div>
        {vista === 'documentos' && <Documentos perfil={sesion.perfil} />}
        {vista === 'auditoria' && (
          <Auditoria
            nombre={sesion.perfil.nombre.split(' ')[0]}
            trazas={trazas}
            traza={traza}
            elegir={setTraza}
            puedeReiniciar={sesion.perfil.rol === 'agente' && !!salud?.permite_reiniciar}
            alReiniciar={reiniciada}
          />
        )}
      </main>
    </div>
  );
}
