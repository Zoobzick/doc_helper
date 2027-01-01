// Keep the last selection when the system dialog is cancelled.
function bindDocumentPicker(button, input, choose) {
    button.addEventListener("click", () => input.click());
    input.addEventListener("change", () => {
        const files = Array.from(input.files);
        input.value = "";
        if (files.length) choose(files);
    });
    for (const name of ["dragenter", "dragover", "dragleave", "drop"]) {
        button.addEventListener(name, event => {
            event.preventDefault();
            button.classList.toggle("bg-light", !button.disabled && ["dragenter", "dragover"].includes(name));
            if (name === "drop" && !button.disabled && event.dataTransfer.files.length) {
                choose(Array.from(event.dataTransfer.files));
            }
        });
    }
}
