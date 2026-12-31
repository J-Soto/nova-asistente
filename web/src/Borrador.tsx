import { useState } from 'react';
import { api, ErrorApi, type Borrador, type Resultado } from './api';
import { Id, nombreDe } from './etiquetas';
import { Fallo, hora, useTarea } from './ui';

const campos = (b: Borrador) => ({
  tipo: b.tipo ?? '',
  descripcion: b.descripcion ?? '',
  id_pedido: b.id_pedido ?? '',
  id_caso: b.id_caso ?? '',
});

const fusionar = (anterior: Borrador, nuevo: Borrador): Borrador => ({
  ...anterior,
  ...nuevo,
  accion: anterior.accion,
  parecidos: nuevo.parecidos_disponibles === undefined ? anterior.parecidos : nuevo.parecidos,
});

const esAmbiguo = (e: unknown) => e instanceof ErrorApi && (e.estado === 0 || e.estado >= 500 || e.tipo === 'formato');

const TIPOS_CASO = ['devolucion', 'garantia', 'producto', 'entrega'];

const ESTADOS: Record<string, string> = {
  propuesto: 'Sin guardar',
  ejecutando: 'Enviando',
  creado: 'Guardado en el CRM',
  incierto: 'Sin confirmar',
  fallido: 'El CRM lo rechazó',
  vencido: 'Vencido',
};

export function TarjetaBorrador({ inicial }: { inicial: Borrador }) {
  const [borrador, setBorrador] = useState(inicial);
  const [forma, setForma] = useState(() => campos(inicial));
  const [conciliado, setConciliado] = useState(false);
  const [reintento, setReintento] = useState(false);
  const [repetido, setRepetido] = useState<string | null>(null);
  const [envios, setEnvios] = useState(0);
  const [perdida, setPerdida] = useState<string | null>(null);
  const [sinEnviar, setSinEnviar] = useState(false);
  const { ocupado, error, correr, limpiar } = useTarea();

  const original = campos(borrador);
  const cambiado = (Object.keys(forma) as (keyof typeof forma)[]).some((k) => forma[k] !== original[k]);
  const editable = borrador.estado === 'propuesto';
  const falta = !forma.descripcion.trim()
    ? 'Escribe una descripción.'
    : forma.descripcion.length > 2000
      ? `La descripción tiene ${forma.descripcion.length.toLocaleString('en-US')} caracteres y el máximo es 2,000.`
      : forma.id_pedido.length > 40
        ? 'El número de pedido es demasiado largo. Un ejemplo: P-1001.'
        : null;
  const otroCaso = forma.tipo !== original.tipo || forma.id_pedido !== original.id_pedido;

  const refrescar = async () => {
    const nuevo = await api.borrador(borrador.id_operacion, borrador.id_conversacion);
    setBorrador((anterior) => fusionar(anterior, nuevo));
    setForma(campos(nuevo));
  };

  const aplicar = (r: Resultado) =>
    setBorrador((b) => ({ ...b, estado: r.estado, detalle: r.detalle, id_caso: r.id_caso ?? b.id_caso }));

  const guardar = () =>
    correr(async () => {
      const nuevo = await api
        .editarBorrador(borrador.id_operacion, borrador.id_conversacion, borrador.huella, {
          tipo: forma.tipo,
          descripcion: forma.descripcion,
          id_pedido: forma.id_pedido || null,
        })
        .catch(async (e) => {
          if (!(e instanceof ErrorApi && e.estado === 409)) throw e;
          // Lo que la persona escribió no se pierde: se muestra junto a la versión actual.
          const texto = forma.descripcion !== original.descripcion ? forma.descripcion : null;
          await refrescar();
          setPerdida(texto);
          throw e;
        });
      setPerdida(null);
      setBorrador((b) => fusionar(b, nuevo));
      setForma(campos(nuevo));
    });

  const confirmar = (simular: boolean) =>
    correr(async () => {
      setConciliado(false);
      setSinEnviar(false);
      setReintento(false);
      try {
        aplicar(await api.confirmar(borrador.id_operacion, borrador.id_conversacion, borrador.huella, simular));
      } catch (e) {
        if (esAmbiguo(e)) setBorrador((b) => ({ ...b, estado: 'incierto' }));
        else if (e instanceof ErrorApi && e.estado === 409) await refrescar();
        throw e;
      }
    });

  const confirmarOtraVez = () =>
    correr(async () => {
      setRepetido(null);
      const r = await api.confirmar(borrador.id_operacion, borrador.id_conversacion, borrador.huella, false);
      const igual = r.estado === 'creado' && r.id_caso === borrador.id_caso;
      const veces = envios + 1;
      setEnvios(veces);
      setRepetido(
        igual
          ? `Confirmación repetida (${veces}): sigue siendo el mismo caso, ${r.id_caso}. No se creó otro.`
          : `La respuesta cambió: estado ${r.estado}, caso ${r.id_caso ?? 'sin número'}. Revisa la tabla de casos.`,
      );
    });

  const conciliar = () =>
    correr(async () => {
      try {
        const r = await api.conciliar(borrador.id_operacion, borrador.id_conversacion);
        aplicar(r);
        setSinEnviar(r.estado === 'propuesto');
        setConciliado(r.estado === 'incierto');
      } catch (e) {
        if (!esAmbiguo(e)) await refrescar();
        throw e;
      }
    });

  const cambiar = (k: keyof typeof forma) => (e: { target: { value: string } }) => {
    limpiar();
    setForma((f) => ({ ...f, [k]: e.target.value }));
  };

  return (
    <section className="tarjeta borrador" aria-label="Borrador de caso">
      <header>
        <h3>
          {editable
            ? 'Revisa el caso antes de guardarlo'
            : borrador.accion === 'actualizar'
              ? 'Actualización del caso'
              : 'Caso nuevo'}
        </h3>
        <span className={`estado estado-${borrador.estado}`} role="status">
          {borrador.detalle === 'cambio_ajeno' ? 'Sin confirmar' : (ESTADOS[borrador.estado] ?? borrador.estado)}
        </span>
      </header>

      <div className="rejilla">
        <label>
          Tipo
          <select value={forma.tipo} onChange={cambiar('tipo')} disabled={!editable || ocupado}>
            {!TIPOS_CASO.includes(forma.tipo) && <option value={forma.tipo}>{nombreDe(forma.tipo)}</option>}
            {TIPOS_CASO.map((t) => (
              <option key={t} value={t}>
                {nombreDe(t)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Pedido
          <input value={forma.id_pedido} onChange={cambiar('id_pedido')} disabled={!editable || ocupado} />
        </label>
        {borrador.accion === 'actualizar' && (
          <label>
            Caso
            <input value={forma.id_caso} readOnly disabled />
          </label>
        )}
        {borrador.descripcion_previa && (
          <div className="ancho">
            Historial del caso (no se edita)
            <p className="tenue previa">{borrador.descripcion_previa}</p>
          </div>
        )}
        <label className="ancho">
          {borrador.descripcion_previa != null ? 'Lo que se agrega' : 'Descripción'}
          <textarea
            rows={3}
            value={forma.descripcion}
            onChange={cambiar('descripcion')}
            disabled={!editable || ocupado}
          />
        </label>
      </div>

      {editable && borrador.parecidos_disponibles === false && (
        <p className="aviso aviso-alerta">
          No se pudo comprobar si ya hay casos parecidos. Revísalo en el CRM antes de confirmar.
        </p>
      )}

      {borrador.parecidos.length > 0 && borrador.estado !== 'creado' && !otroCaso && (
        <div className="parecidos">
          <h4>
            {borrador.parecidos.length === 1
              ? 'Ya hay un caso abierto parecido'
              : `Ya hay ${borrador.parecidos.length} casos abiertos parecidos`}
          </h4>
          <ul>
            {borrador.parecidos.map((c, i) => (
              <li key={c.id_caso ?? i}>
                <strong>{c.id_caso}</strong>, {nombreDe(c.tipo).toLowerCase()}, {c.id_pedido ?? 'sin pedido'}:{' '}
                {c.descripcion}
              </li>
            ))}
          </ul>
        </div>
      )}

      <Fallo mensaje={(editable && falta) || error} />
      {perdida && (
        <div className="aviso aviso-alerta bloque">
          <strong>Tu texto no se guardó.</strong> Cópialo si lo necesitas:
          <p className="previa">{perdida}</p>
        </div>
      )}
      {editable && borrador.detalle?.startsWith('espera:') && (
        <p className="aviso aviso-alerta">
          El CRM está recibiendo demasiadas solicitudes y no guardó el caso. Espera{' '}
          {borrador.detalle.slice('espera:'.length)} segundos y confírmalo otra vez.
        </p>
      )}
      {editable && sinEnviar && (
        <p className="aviso aviso-info">
          El envío no llegó a salir: el CRM no tiene este caso. Puedes confirmarlo otra vez.
        </p>
      )}
      {editable && (
        <div className="acciones">
          {cambiado && (
            <button type="button" className="principal" onClick={guardar} disabled={ocupado || !!falta}>
              Actualizar borrador
            </button>
          )}
          {cambiado && (
            <button type="button" onClick={() => (setForma(original), limpiar())} disabled={ocupado}>
              Descartar cambios
            </button>
          )}
          <button
            type="button"
            className="principal"
            onClick={() => confirmar(false)}
            disabled={ocupado || cambiado || !!falta}
          >
            Confirmar y guardar el caso
          </button>
          {cambiado && <span className="tenue">Actualiza el borrador para poder confirmar.</span>}
          {!cambiado && borrador.vence_en && (
            <span className="tenue">Vence a las {hora(borrador.vence_en)}, hora de México</span>
          )}
        </div>
      )}
      {editable && (
        <div className="prueba">
          <p>
            <strong>Solo en la demo.</strong> Guarda el caso y corta la conexión antes de recibir la respuesta. Sirve
            para comprobar que no se duplica.
          </p>
          <button type="button" onClick={() => confirmar(true)} disabled={ocupado || cambiado || !!falta}>
            Guardar con la red cortada
          </button>
        </div>
      )}

      {borrador.estado === 'ejecutando' && (
        <div className="acciones">
          <span>La operación sigue en curso. No la envíes otra vez.</span>
          <button type="button" onClick={() => correr(refrescar)} disabled={ocupado}>
            Consultar estado
          </button>
          <button type="button" onClick={conciliar} disabled={ocupado}>
            Buscar el caso en el CRM
          </button>
        </div>
      )}

      {borrador.estado === 'incierto' && (
        <div className="aviso aviso-alerta bloque">
          <p>
            No sabemos si el CRM guardó el caso. No prometas un número. Búscalo con la clave de la operación{' '}
            <Id valor={borrador.id_operacion} />: esto solo consulta, no envía nada.
          </p>
          <button type="button" className="principal" onClick={conciliar} disabled={ocupado}>
            Conciliar: buscar el caso en el CRM
          </button>
          {conciliado && (
            <div className="acciones">
              <p>Todavía no aparece en el CRM.</p>
              <label className="casilla">
                <input type="checkbox" checked={reintento} onChange={(e) => setReintento(e.target.checked)} />
                Confirmo reintentar con la misma clave
              </label>
              <button type="button" onClick={() => confirmar(false)} disabled={ocupado || !reintento}>
                Reintentar envío
              </button>
            </div>
          )}
        </div>
      )}

      {borrador.estado === 'creado' && (
        <>
          <p className="resultado">
            Número de caso: <strong>{borrador.id_caso ?? 'sin número informado'}</strong>
          </p>
          {borrador.detalle === 'cambio_posterior' && (
            <p>Alguien modificó este caso después. Revísalo en el CRM antes de contestar.</p>
          )}
          <div className="acciones">
            <button type="button" onClick={confirmarOtraVez} disabled={ocupado}>
              Confirmar otra vez
            </button>
            {repetido && <span role="status">{repetido}</span>}
          </div>
        </>
      )}
      {borrador.estado === 'fallido' && (
        <p>
          {borrador.detalle !== 'cambio_ajeno' && 'No se guardó. '}
          {borrador.detalle && nombreDe(borrador.detalle)}
        </p>
      )}
      {borrador.estado === 'vencido' && <p>Pide al asistente un borrador nuevo.</p>}
      {ocupado && (
        <p className="tenue" role="status">
          Procesando…
        </p>
      )}
    </section>
  );
}
