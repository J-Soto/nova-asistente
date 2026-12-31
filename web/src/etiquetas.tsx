const NOMBRES: Record<string, string> = {
  devolucion: 'Devolución',
  aviso_dano: 'Aviso de daño',
  producto_no_coincide: 'el producto no es el de ese pedido',
  garantia: 'Garantía',
  producto: 'Producto',
  entrega: 'Entrega',
  embalaje: 'Embalaje',
  conservacion: 'Conservación',
  otro: 'Otro',
  politica: 'Política',
  contrato: 'Contrato',
  ficha: 'Ficha técnica',
  pedido: 'Pedido',
  regla: 'Regla',
  agente: 'Agente',
  cliente: 'Cliente',
  crear: 'Crear',
  actualizar: 'Actualizar',
  recepcion: 'La recepción',
  dias: 'días',
  meses: 'meses',
  abierto: 'Abierto',
  cerrado: 'Cerrado',
  registrado: 'Registrado',
  surtido: 'Surtido',
  'en ruta': 'En ruta',
  entregado: 'Entregado',
  cancelado: 'Cancelado',
  verificado: 'Verificado',
  pendiente: 'Pendiente',
  sin_contrato_confirmado: 'Sin contrato propio',
  envio_interrumpido: 'el envío se interrumpió',
  caso_invalido: 'el número de caso no es válido',
  otra_cuenta: 'El caso pertenece a otra cuenta',
  solo_agentes: 'solo un agente puede registrar casos',
  un_pedido_a_la_vez: 'cada pedido tiene su propio plazo',
  cambio_ajeno:
    'El caso cambió en el CRM y no podemos confirmar que esté tu actualización. Revísalo antes de repetirla.',
  no_encontrado: 'no encontrado',
  falta_verificar: 'falta verificar a quien llama',
  falta_cliente: 'falta elegir un cliente',
  busca_primero: 'debe buscar antes de derivar',
  usa_buscar_documentos: 'el aviso por daño está en la política, no en el plazo de devolución',
  no_solicitado: 'nadie pidió registrar un caso',
  ya_preparado: 'ya hay un borrador',
  pedido_no_encontrado: 'ese pedido no es de este cliente',
  es_un_producto_usa_buscar_documentos: 'es un código de producto, no un pedido',
  interno: 'error interno',
};

export const nombreDe = (valor: unknown): string => {
  const texto = String(valor ?? '');
  if (!texto) return 'sin dato';
  return NOMBRES[texto] ?? texto.replaceAll('_', ' ');
};

export const fecha = (valor: unknown): string => {
  const partes = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(valor ?? ''));
  return partes ? `${partes[3]}/${partes[2]}/${partes[1]}` : 'sin dato';
};

const formatoMonto = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const monto = (valor: unknown): string =>
  valor === null || valor === undefined || valor === '' || Number.isNaN(Number(valor))
    ? 'sin dato'
    : `${formatoMonto.format(Number(valor))} MXN`;

export const plazoTexto = (plazo: unknown, unidad: unknown): string => {
  if (plazo === null || plazo === undefined) return 'Ver texto';
  const uno = Number(plazo) === 1;
  const nombre =
    unidad === 'dias' ? (uno ? 'día' : 'días') : unidad === 'meses' ? (uno ? 'mes' : 'meses') : String(unidad ?? '');
  return `${String(plazo)} ${nombre}`.trim();
};

export function Id({ valor }: { valor: string }) {
  return (
    <code className="id" title={valor}>
      {valor.length > 8 ? valor.slice(0, 8) : valor}
    </code>
  );
}

export function seccionCorta(seccion: string | null | undefined): string | null {
  if (!seccion) return null;
  return seccion.length > 60 ? 'Tabla' : seccion;
}
