use std::path::Path;

fn check_directory(directory: &Path) {
    for entry in std::fs::read_dir(directory).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            if path.file_name().unwrap() != "data" {
                check_directory(&path);
            }
            continue;
        }
        if !matches!(path.extension().and_then(|s| s.to_str()), Some("rs" | "py")) {
            continue;
        }
        let source = std::fs::read_to_string(&path).unwrap();
        for forbidden in [
            "Statement::from_string",
            "from_raw_sql",
            "execute_unprepared",
            "Expr::cust",
            "sqlx::query",
            "import sqlite3",
            ".execute(",
            ".executemany(",
        ] {
            assert!(
                !source.contains(forbidden),
                "Native SQL escape hatch {forbidden} in {}",
                path.display()
            );
        }
    }
}

#[test]
fn application_database_access_remains_orm_only() {
    let server = Path::new(env!("CARGO_MANIFEST_DIR"));
    check_directory(&server.join("src"));
    check_directory(&server.parent().unwrap().join("desktop/src/my_package"));
}
