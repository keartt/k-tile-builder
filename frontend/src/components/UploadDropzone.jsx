import { useRef, useState } from 'react';

/**
 * 드래그앤드롭 + 클릭으로 단일 파일을 선택한다. 디자인 토큰 기반 — inline 스타일은
 * 동적 hover/drag 상태에만 한정.
 *
 * @param {{
 *   onFileSelected: (file: File) => void,
 *   file: File | null,
 *   accept?: string,        // input[type=file] accept (선택)
 *   hint?: React.ReactNode, // placeholder 보조 안내
 *   compact?: boolean,
 * }} props
 */
export function UploadDropzone({ onFileSelected, file, accept, hint, compact = false }) {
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

  return (
    <div
      className={`dropzone${isDragOver ? ' dropzone--drag' : ''}${compact ? ' dropzone--compact' : ''}`}
      onClick={openPicker}
      onDrop={onDrop}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          openPicker();
        }
      }}
    >
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        className="sr-only"
        onChange={(e) => handleFiles(e.target.files)}
      />
      {file ? (
        <div className="dropzone__filled">
          <div className="dropzone__filename">{file.name}</div>
          <div className="dropzone__meta">
            {formatBytes(file.size)} · 클릭 또는 드래그하여 변경
          </div>
        </div>
      ) : (
        <div className="dropzone__empty">
          <div className="dropzone__headline">파일을 드래그하거나 클릭하여 선택</div>
          <div className="dropzone__meta">
            {hint ?? 'GeoTIFF / SHP / glTF 등 tile_type 에 맞는 원천 파일'}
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
