// Recargar la página no debe perder la conversación. Vive en la pestaña y se borra al salir.
const PREFIJO = 'nova:';

export function guardar(clave: string, valor: unknown): void {
  try {
    if (valor === null) sessionStorage.removeItem(PREFIJO + clave);
    else sessionStorage.setItem(PREFIJO + clave, JSON.stringify(valor));
  } catch {
    // Sin almacenamiento solo se pierde la recarga: la pantalla sigue funcionando.
  }
}

export function leer<T>(clave: string): T | null {
  try {
    return JSON.parse(sessionStorage.getItem(PREFIJO + clave) ?? 'null') as T | null;
  } catch {
    return null;
  }
}

export function olvidar(): void {
  guardar('sesion', null);
  guardar('conversacion', null);
  guardar('trazas', null);
}
