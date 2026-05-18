import { useRef, useState } from 'react';

/**
 * 드래그앤드롭 + 클릭으로 단일 파일을 선택한다.
 *
 * @param {{
 *   onFileSelected: (file: File) => void,
 *   file: File | null,
 * }} props
 */
export function UploadDropzone({ onFileSelected, file }) {
  const inputRef = useRef(null);
  const [isDragOver, setIsDragOver] = useState(false);

  const openPicker = () => inputRef.current?.click();

  const handleFiles = (files) => {
    if (!files || files.length === 0) return;
    onFileSelected(files[0]);
  };

  const onDrop = (e) => {
    e.preventDefault();
    setIsDragOver(false);
    handleFiles(e.dataTransfer?.files);
  };

  const onDragOver = (e) => {
    e.preventDefault();
    setIsDragOver(true);
  };

  const onDragLeave = (e) => {
    e.preventDefault();
    setIsDragOver(false);
  };

  const dropzoneStyle = {
    border: isDragOver ? '2px dashed #0366d6' : '2px dashed #ccc',
    background: isDragOver ? '#f0f7ff' : '#fafafa',
    borderRadius: 6,
    padding: 24,
    textAlign: 'center',
    cursor: 'pointer',
    transition: 'border-color 0.15s, background 0.15s',
  };

  return (
    <div
      style={dropzoneStyle}
      onClick={openPicker}
      onDrop={onDrop}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') openPicker();
      }}
    >
      <input
        ref={inputRef}
        type="file"
        style={{ display: 'none' }}
        onChange={(e) => handleFiles(e.target.files)}
      />
      {file ? (
        <div>
          <div style={{ fontWeight: 600 }}>{file.name}</div>
          <div style={{ color: '#666', fontSize: 13, marginTop: 4 }}>
            {formatBytes(file.size)} · 클릭 또는 드래그하여 변경
          </div>
        </div>
      ) : (
        <div>
          <div style={{ fontWeight: 600 }}>파일을 드래그하거나 클릭하여 선택</div>
          <div style={{ color: '#666', fontSize: 13, marginTop: 4 }}>
            GeoTIFF / SHP / glTF 등 tile_type에 맞는 원천 파일
          </div>
        </div>
      )}
    </div>
  );
}

function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return '-';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let n = bytes;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}
