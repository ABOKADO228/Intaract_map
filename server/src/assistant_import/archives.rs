//! Archive paths are metadata only. Payloads are read into memory, never extracted.
use super::{MAX_BYTES, MAX_ROWS, Upload, decode, suffix};
use crate::error::{Result, bad};
use std::{
    collections::BTreeMap,
    io::{Cursor, Read},
};

const MAX_ENTRIES: usize = 1000;
const DECODER_MEMORY_KIB: usize = 64 * 1024;

#[derive(Default)]
struct Contents {
    files: BTreeMap<String, Vec<u8>>,
    bytes: usize,
    entries: usize,
}
impl Contents {
    fn charge(&mut self, size: u64) -> Result<()> {
        if size > (MAX_BYTES - self.bytes) as u64 {
            return Err(bad("Файлы и распакованные данные: не более 24 MiB."));
        }
        self.bytes += size as usize;
        Ok(())
    }
    fn entry(&mut self, name: &str, size: u64, attributes: u32) -> Result<String> {
        self.entries += 1;
        if self.entries > MAX_ENTRIES {
            return Err(bad("В архивах не более 1000 записей за импорт."));
        }
        let name = name.replace('\\', "/");
        if name.is_empty()
            || name.starts_with('/')
            || name.contains(':')
            || name.chars().any(char::is_control)
            || name.split('/').any(|p| p == ".." || p == ".")
        {
            return Err(bad("Небезопасный путь в архиве."));
        }
        // Unix modes (including their 7z upper-word form) and Windows reparse points.
        if attributes & 0xf000 == 0xa000
            || (attributes >> 16) & 0xf000 == 0xa000
            || attributes & 0x400 != 0
        {
            return Err(bad("Ссылки внутри архивов не поддерживаются."));
        }
        self.charge(size)?;
        Ok(name)
    }
    fn insert(&mut self, index: usize, name: String, data: Vec<u8>, size: u64) -> Result<()> {
        if data.len() as u64 != size {
            return Err(bad("Размер файла не совпадает с заголовком архива."));
        }
        if self.files.insert(format!("{index}/{name}"), data).is_some() {
            return Err(bad("Повторяющийся путь в архиве."));
        }
        Ok(())
    }
}

fn read_bounded(reader: &mut dyn Read, size: u64) -> Result<Vec<u8>> {
    let mut data = Vec::new();
    reader
        .take(size + 1)
        .read_to_end(&mut data)
        .map_err(|_| bad("Не удалось прочитать файл из архива."))?;
    if data.len() as u64 != size {
        return Err(bad("Повреждённое содержимое архива."));
    }
    Ok(data)
}

fn zip(data: Vec<u8>, index: usize, contents: &mut Contents) -> Result<()> {
    let mut archive =
        zip::ZipArchive::new(Cursor::new(data)).map_err(|_| bad("Не удалось прочитать ZIP."))?;
    if archive.len() > MAX_ENTRIES {
        return Err(bad("В архиве не более 1000 записей."));
    }
    for i in 0..archive.len() {
        let mut entry = archive
            .by_index(i)
            .map_err(|_| bad("Повреждённый или зашифрованный ZIP."))?;
        let raw_name = entry
            .name()
            .map_err(|_| bad("Некорректное имя в ZIP."))?
            .into_owned();
        if entry.is_symlink() {
            return Err(bad("Ссылки внутри ZIP не поддерживаются."));
        }
        let size = entry.size();
        let name = contents.entry(&raw_name, size, 0)?;
        if entry.is_dir() {
            continue;
        }
        let bytes = read_bounded(&mut entry, size)?;
        contents.insert(index, name, bytes, size)?;
    }
    Ok(())
}

fn sevenz(data: Vec<u8>, index: usize, contents: &mut Contents) -> Result<()> {
    let mut reader = sevenz_rust2::ArchiveReader::new_with_memory_limit(
        Cursor::new(data), sevenz_rust2::Password::empty(), DECODER_MEMORY_KIB,
    ).map_err(|_| bad("Не удалось прочитать 7Z: повреждённый, зашифрованный архив или превышен лимит памяти декодера 64 MiB."))?;
    reader.set_thread_count(1);
    // Validate the entire manifest and expansion budget before decoding a solid block.
    for (i, entry) in reader.archive().files.iter().enumerate() {
        if reader.archive().is_file_encrypted(i) || entry.is_anti_item {
            return Err(bad(
                "Зашифрованные и служебные записи 7Z не поддерживаются.",
            ));
        }
        contents.entry(&entry.name, entry.size, entry.windows_attributes)?;
    }
    let mut failure = None;
    reader
        .for_each_entries(|entry, stream| {
            if entry.is_directory {
                return Ok(true);
            }
            let result = read_bounded(stream, entry.size).and_then(|bytes| {
                contents.insert(index, entry.name.replace('\\', "/"), bytes, entry.size)
            });
            if let Err(error) = result {
                failure = Some(error);
                return Err(std::io::Error::other("Archive entry rejected").into());
            }
            Ok(true)
        })
        .map_err(|_| {
            failure.unwrap_or_else(|| {
                bad("Повреждённый или неподдерживаемый 7Z. Проверьте архив и метод сжатия.")
            })
        })?;
    Ok(())
}

fn rar(data: Vec<u8>, index: usize, contents: &mut Contents) -> Result<()> {
    // UnRAR needs a seekable filename. Only this fixed staging path is written.
    let temp = tempfile::tempdir().map_err(|_| bad("Не удалось подготовить RAR."))?;
    let path = temp.path().join("archive.rar");
    std::fs::write(&path, data).map_err(|_| bad("Не удалось подготовить RAR."))?;
    let mut archive = unrar::Archive::new(&path)
        .open_for_processing()
        .map_err(|_| bad("Не удалось прочитать RAR: повреждённый или зашифрованный архив."))?;
    if archive.has_encrypted_headers() || !matches!(archive.volume_info(), unrar::VolumeInfo::None)
    {
        return Err(bad(
            "Зашифрованные и многотомные RAR не поддерживаются. Загрузите один обычный архив без пароля.",
        ));
    }
    while let Some(header) = archive
        .read_header()
        .map_err(|_| bad("Повреждённый или зашифрованный заголовок RAR."))?
    {
        let entry = header.entry();
        if entry.is_encrypted() || entry.is_split() {
            return Err(bad(
                "Зашифрованные и многотомные файлы RAR не поддерживаются.",
            ));
        }
        let raw_name = entry
            .filename
            .to_str()
            .ok_or_else(|| bad("Некорректное имя файла в RAR."))?;
        let size = entry.unpacked_size;
        let name = contents.entry(raw_name, size, entry.file_attr)?;
        if entry.is_directory() {
            archive = header
                .skip()
                .map_err(|_| bad("Повреждённый каталог RAR."))?;
        } else {
            let (bytes,next) = header.read().map_err(|_| bad("Не удалось прочитать файл из RAR. Архив повреждён или использует неподдерживаемое сжатие."))?;
            contents.insert(index, name, bytes, size)?;
            archive = next;
        }
    }
    Ok(())
}

pub(super) fn unpack(uploads: Vec<Upload>) -> Result<BTreeMap<String, Vec<u8>>> {
    if uploads.is_empty() || uploads.len() > MAX_ROWS {
        return Err(bad("Выберите от 1 до 100 файлов."));
    }
    let mut contents = Contents::default();
    for (index, upload) in uploads.into_iter().enumerate() {
        crate::validate_name(&upload.name)?;
        let data = decode(&upload.data)?;
        contents.charge(data.len() as u64)?;
        match suffix(&upload.name).as_str() {
            "zip" => zip(data, index, &mut contents)?,
            "7z" => sevenz(data, index, &mut contents)?,
            "rar" => rar(data, index, &mut contents)?,
            _ => {
                contents
                    .files
                    .insert(format!("{index}/{}", upload.name), data);
            }
        }
    }
    Ok(contents.files)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_readers_share_path_count_and_expansion_checks() {
        for path in [
            "../escape.car",
            "nested/../../escape",
            "/absolute",
            "\\\\server\\file",
            "C:\\file",
            "folder/a\nb",
        ] {
            assert!(Contents::default().entry(path, 0, 0).is_err(), "{path}");
        }
        for attrs in [0xa1ff, 0xa1ff0000, 0x400] {
            assert!(Contents::default().entry("link.car", 0, attrs).is_err());
        }
        let mut c = Contents::default();
        assert_eq!(
            c.entry("folder\\well.car", 1, 0).unwrap(),
            "folder/well.car"
        );
        assert!(c.entry("big.car", MAX_BYTES as u64, 0).is_err());
        c.entries = MAX_ENTRIES;
        assert!(c.entry("last.car", 0, 0).is_err());
    }
}
