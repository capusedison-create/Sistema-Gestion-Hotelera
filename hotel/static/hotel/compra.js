const formulario = document.querySelector("#compra");
const tarjeta = document.querySelector("#tarjeta-demostracion");
const metodo = formulario.elements.metodo;
const simulacion = formulario.elements.tarjeta_demo;
const numero = document.querySelector("#numero-prueba");
const vencimiento = document.querySelector("#vencimiento-prueba");
const codigo = document.querySelector("#codigo-prueba");
const errorTarjeta = document.querySelector("#error-tarjeta");
const aprobada = "4242424242424242";
const rechazada = "4000000000000002";

function actualizarMetodo() {
    tarjeta.hidden = metodo.value !== "tarjeta_demo";
    errorTarjeta.hidden = true;
}

metodo.addEventListener("change", actualizarMetodo);
actualizarMetodo();

document.querySelector("#usar-tarjeta").addEventListener("click", () => {
    numero.value = "4242 4242 4242 4242";
    vencimiento.value = "12/" + (Number(tarjeta.dataset.anio) + 1);
    codigo.value = "123";
    errorTarjeta.hidden = true;
});

formulario.addEventListener("submit", (evento) => {
    simulacion.value = "";
    if (metodo.value !== "tarjeta_demo") return;

    const numeroSinEspacios = numero.value.replace(/\s|-/g, "");
    const fecha = vencimiento.value.match(/^(0[1-9]|1[0-2])\/([0-9]{4})$/);
    const hoy = new Date();
    let error = "";
    let campo;

    if (![aprobada, rechazada].includes(numeroSinEspacios)) {
        error = "Pulsa «Usar tarjeta de prueba» para cargar un número válido de demostración.";
        campo = numero;
    } else if (!fecha || Number(fecha[2]) * 12 + Number(fecha[1]) <
               hoy.getFullYear() * 12 + hoy.getMonth() + 1) {
        error = "Escribe un vencimiento vigente con formato MM/AAAA.";
        campo = vencimiento;
    } else if (codigo.value !== "123") {
        error = "El CVV de la tarjeta de prueba es 123.";
        campo = codigo;
    }

    if (error) {
        evento.preventDefault();
        errorTarjeta.textContent = error;
        errorTarjeta.hidden = false;
        campo.focus();
    } else {
        // El servidor recibe solamente el resultado de la simulación.
        simulacion.value = numeroSinEspacios === aprobada ? "aprobada" : "rechazada";
    }
});
