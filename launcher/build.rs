fn main() {
    println!("cargo:rerun-if-changed=payload");
    #[cfg(windows)]
    {
        let mut res = winresource::WindowsResource::new();
        if std::path::Path::new("payload/lumira.ico").exists() {
            res.set_icon("payload/lumira.ico");
        }
        res.set("ProductName", "Lumira Studio");
        res.set("FileDescription", "Lumira Studio");
        res.compile().expect("could not add the icon");
    }
}
