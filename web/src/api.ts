export interface Perfil {
  id_actor: string;
  nombre: string;
  rol: string;
  id_cliente: string | null;
  regiones: string[];
}

export interface Salud {
  estado: string;
  proveedor: string;
  modelo: string;
  motivo_sin_ia: string | null;
  permite_reiniciar: boolean;
  requiere_codigo: boolean;
  vectores: { proveedor: string; modelo: string | null; dimensiones: number };
}

export interface Cliente {
  id_cliente: string;
  razon_social: string;
  region?: string;
  tipo_contrato?: string;
}

export type Parametros = Record<string, unknown>;

export interface Evidencia {
  id: string;
  tipo: string;
  titulo: string;
  version: number | null;
  pagina: number | null;
  seccion: string | null;
  texto: string;
  parametros?: Parametros;
  posiciones?: Parametros;
}

export interface Regla {
  tema: string;
  manda: string | null;
  plazo: number | null;
  unidad: string | null;
  dias_transcurridos: number | null;
  dentro_del_plazo: boolean | null;
  vence?: string;
  sin_entrega?: boolean;
  estado?: string;
  fuente: string | null;
  desplazada: string | null;
  estado_contrato: string | null;
  /** La fuente que deja fuera a los refrigerados, y si la pregunta trata de ellos. */
  exclusion?: string;
  por_frio?: boolean;
}

export interface Caso {
  id_caso?: string;
  id_externo?: string | null;
  id_cuenta?: string;
  razon_social?: string;
  id_cliente?: string;
  id_pedido?: string | null;
  tipo?: string;
  descripcion?: string;
  estatus?: string;
  agente?: string;
  fecha?: string;
}

export interface Borrador {
  id_operacion: string;
  id_conversacion: string;
  accion: string;
  tipo: string;
  descripcion: string;
  descripcion_previa?: string | null;
  id_pedido: string | null;
  id_caso: string | null;
  huella: string;
  estado: string;
  detalle?: string | null;
  vence_en?: string | null;
  parecidos: Caso[];
  parecidos_disponibles?: boolean;
}

export interface Paso {
  herramienta: string;
  argumentos: Parametros;
  resultado: unknown;
  ms: number;
}

export interface RespuestaTurno {
  id_turno: string;
  traza: string;
  tipo: 'respuesta' | 'aclaracion' | 'sin_evidencia' | 'derivacion' | 'bloqueo';
  modo: 'ia' | 'sin_ia';
  motivo_modo?: string | null;
  afirmaciones: { texto: string; citas: string[] }[];
  aclaracion: string | null;
  evidencias: Evidencia[];
  regla: Regla | null;
  borrador: Borrador | null;
  candidatos: unknown[];
  pasos: Paso[];
  descartadas: number;
  tokens: { entrada: number; salida: number };
  ms: number;
}

export interface ConversacionGuardada {
  id_cliente: string | null;
  interlocutor_verificado: boolean;
  turnos: { pregunta: string; respuesta: RespuestaTurno }[];
}

export interface Pedido {
  id_pedido: string;
  estatus: string | null;
  fecha?: string;
  fecha_estimada_entrega?: string | null;
  fecha_entrega_real?: string | null;
  monto?: number | string;
  sku?: string;
  corte_origen?: string;
  frescura?: 'reciente' | 'atrasada' | 'vencida';
}

export interface EventoAuditoria {
  id_evento?: number;
  momento: string;
  evento: string;
  id_actor?: string;
  id_cliente?: string | null;
  solicitado_por: string;
  ejecutado_por: string;
  detalle?: Parametros;
}

export type Registro = Record<string, unknown>;

export class ErrorApi extends Error {
  readonly estado: number;
  readonly tipo: string;

  constructor(estado: number, tipo: string, mensaje: string) {
    super(mensaje);
    this.estado = estado;
    this.tipo = tipo;
  }
}

const SIN_SERVIDOR =
  'El servidor no responde. Si la demo llevaba un rato sin uso, tarda cerca de un minuto en despertar: vuelve a intentar.';

let ficha: string | null = null;
let alVencer: () => void = () => {};

export function fijarSesion(token: string | null, vencida?: () => void): void {
  ficha = token;
  if (vencida) alVencer = vencida;
}

function mensajeDe(estado: number, mensaje: string | undefined, espera: number | null): string {
  if (estado === 401)
    return ficha ? 'La sesión venció. Vuelve a ingresar con tu perfil.' : (mensaje ?? 'No se pudo iniciar la sesión.');
  if (estado === 404) return 'No existe o tu perfil no tiene acceso.';
  if (estado === 429) {
    const cuando = espera ? ` en ${espera} segundos` : ' en un momento';
    return `${mensaje ?? 'Llegaste al límite de consultas.'} Vuelve a intentar${cuando}.`;
  }
  if (estado >= 500 && !mensaje) return 'Algo falló en el servidor. Vuelve a intentar.';
  return (
    mensaje ??
    (estado === 409 ? 'El contenido cambió. Revisa la versión actual.' : `No se pudo completar (error ${estado}).`)
  );
}

async function errorDe(r: Response, conFicha: string | null): Promise<ErrorApi> {
  const cuerpo = (await r.json().catch(() => null)) as {
    error?: { tipo?: string; mensaje?: string };
    detail?: unknown;
  } | null;
  const espera = Number(r.headers.get('Retry-After')) || null;
  const detalle = typeof cuerpo?.detail === 'string' ? cuerpo.detail : undefined;
  // Una respuesta atrasada de otra sesión no debe cerrar la actual.
  if (r.status === 401 && conFicha && conFicha === ficha) alVencer();

  const sinApi = !cuerpo && r.status >= 500;
  const mensaje = sinApi ? SIN_SERVIDOR : mensajeDe(r.status, cuerpo?.error?.mensaje ?? detalle, espera);
  return new ErrorApi(r.status, cuerpo?.error?.tipo ?? 'http', mensaje);
}

const ESPERA = 75_000;
// Un modelo local o lento puede tardar hasta 90 s en el servidor: el navegador espera un poco más.
const ESPERA_TURNO = 100_000;

async function enviar(metodo: string, ruta: string, cuerpo?: unknown, espera = ESPERA): Promise<Response> {
  const cabeceras: Record<string, string> = {};
  const conFicha = ficha;
  if (conFicha) cabeceras.Authorization = `Bearer ${conFicha}`;
  if (cuerpo !== undefined) cabeceras['Content-Type'] = 'application/json';
  let r: Response;
  try {
    r = await fetch(ruta, {
      method: metodo,
      headers: cabeceras,
      body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
      signal: AbortSignal.timeout(espera),
    });
  } catch {
    throw new ErrorApi(0, 'red', SIN_SERVIDOR);
  }
  if (!r.ok) throw await errorDe(r, conFicha);
  return r;
}

async function pedir<T>(metodo: string, ruta: string, cuerpo?: unknown, espera?: number): Promise<T> {
  const r = await enviar(metodo, ruta, cuerpo, espera);
  try {
    return (await r.json()) as T;
  } catch {
    throw new ErrorApi(r.status, 'formato', 'El servidor devolvió una respuesta que no se pudo leer.');
  }
}

export async function pedirImagen(ruta: string): Promise<Blob> {
  return (await enviar('GET', ruta)).blob();
}

type BorradorApi = Omit<Borrador, 'parecidos'> & { parecidos?: Caso[] };

function aBorrador(dato: BorradorApi): Borrador {
  return { ...dato, parecidos: (dato.parecidos ?? []).map(aCaso) };
}

const aCaso = (c: Caso & { contenido?: Caso }): Caso => ({ ...c.contenido, ...c });

const q = encodeURIComponent;

export interface Resultado {
  estado: string;
  id_caso: string | null;
  detalle: string | null;
}

function aResultado({ estado, id_caso, detalle }: Partial<Resultado>): Resultado {
  return { estado: estado ?? 'incierto', id_caso: id_caso ?? null, detalle: detalle ?? null };
}

export const api = {
  salud: () => pedir<Salud>('GET', '/api/salud'),
  perfiles: () => pedir<Perfil[]>('GET', '/api/perfiles'),
  ingresar: (id_actor: string, codigo: string) =>
    pedir<{ token: string; perfil: Perfil }>('POST', '/api/sesion', { id_actor, codigo }),
  clientes: (texto: string) => pedir<Cliente[]>('GET', `/api/clientes?texto=${q(texto)}`),
  pedido: (id: string, conversacion: string) =>
    pedir<Pedido>('GET', `/api/pedidos/${q(id)}?conversacion=${q(conversacion)}`),
  async conversacion(id_cliente: string | null, interlocutor_verificado: boolean): Promise<string> {
    const r = await pedir<{ id_conversacion: string }>('POST', '/api/conversaciones', {
      id_cliente,
      interlocutor_verificado,
    });
    return r.id_conversacion;
  },
  async retomar(conversacion: string): Promise<ConversacionGuardada> {
    const r = await pedir<ConversacionGuardada>('GET', `/api/conversaciones/${q(conversacion)}`);
    const turnos = await Promise.all(
      r.turnos.map(async ({ pregunta, respuesta }) => {
        const previo = respuesta.borrador ? aBorrador(respuesta.borrador) : null;
        const borrador = previo && { ...previo, ...(await this.borrador(previo.id_operacion, conversacion)) };
        return { pregunta, respuesta: { ...respuesta, borrador } };
      }),
    );
    return { ...r, turnos };
  },
  async turno(conversacion: string, texto: string): Promise<RespuestaTurno> {
    const r = await pedir<RespuestaTurno>(
      'POST',
      `/api/conversaciones/${q(conversacion)}/turnos`,
      { texto },
      ESPERA_TURNO,
    );
    return { ...r, borrador: r.borrador ? aBorrador(r.borrador) : null };
  },
  async cita(id: string, conversacion: string): Promise<Evidencia> {
    const r = await pedir<{ evidencia: Evidencia }>('GET', `/api/citas/${q(id)}?conversacion=${q(conversacion)}`);
    return r.evidencia;
  },
  rutaImagenCita: (id: string, conversacion: string) => `/api/citas/${q(id)}/imagen?conversacion=${q(conversacion)}`,
  rutaImagenPagina: (id: string, pagina: number) => `/api/ingesta/documentos/${q(id)}/paginas/${pagina}/imagen`,
  borrador: async (id: string, conversacion: string) =>
    aBorrador(await pedir('GET', `/api/borradores/${q(id)}?conversacion=${q(conversacion)}`)),
  editarBorrador: async (id: string, conversacion: string, huella: string, cambios: Registro) =>
    aBorrador(await pedir('PATCH', `/api/borradores/${q(id)}?conversacion=${q(conversacion)}`, { huella, cambios })),
  confirmar: async (id: string, conversacion: string, huella: string, simular_corte: boolean) =>
    aResultado(
      await pedir('POST', `/api/borradores/${q(id)}/confirmaciones?conversacion=${q(conversacion)}`, {
        huella,
        simular_corte,
      }),
    ),
  conciliar: async (id: string, conversacion: string) =>
    aResultado(await pedir('POST', `/api/borradores/${q(id)}/conciliar?conversacion=${q(conversacion)}`)),
  casosCrm: async () => (await pedir<Caso[]>('GET', '/api/crm/control')).map(aCaso),
  reiniciarDemo: () => pedir<unknown>('POST', '/api/demo/reiniciar'),
  auditoria: (traza: string) => pedir<EventoAuditoria[]>('GET', `/api/auditoria/${q(traza)}`),
  documentos: () => pedir<Registro[]>('GET', '/api/ingesta/documentos'),
  documento: (id: string) => pedir<Registro>('GET', `/api/ingesta/documentos/${q(id)}`),
  reprocesar: (id: string) =>
    pedir<{ estado: string; huella: string; paginas?: number }>('POST', `/api/ingesta/documentos/${q(id)}/reprocesar`),
  erp: () => pedir<Registro>('GET', '/api/ingesta/erp'),
};
