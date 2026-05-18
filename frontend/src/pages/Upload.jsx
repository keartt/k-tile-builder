import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { uploadTileset } from '../api/tilesets';
import { TILE_TYPES, TILE_TYPE_LABELS } from '../constants/tileTypes';
import { UploadDropzone } from '../components/UploadDropzone';

export function Upload() {
  const navigate = useNavigate();

  const [file, setFile] = useState(null);
  const [name, setName] = useState('');
  const [tileType, setTileType] = useState('wmts');
  const [sourceCrs, setSourceCrs] = useState('');
  const [description, setDescription] = useState('');
  const [progress, setProgress] = useState(0);

  const mutation = useMutation({
    mutationFn: () =>
      uploadTileset({
        file,
        name,
        tile_type: tileType,
        source_crs: sourceCrs || undefined,
        description: description || undefined,
        onUploadProgress: (evt) => {
          if (evt.total) {
            setProgress(Math.round((evt.loaded / evt.total) * 100));
          } else {
            setProgress(0);
          }
        },
      }),
    onSuccess: (data) => {
      navigate(`/viewer/${data.id}`);
    },
  });

  const canSubmit = !!file && name.trim().length > 0 && !mutation.isPending;

  const onSubmit = (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    setProgress(0);
    mutation.mutate();
  };

  return (
    <section>
      <h1>업로드</h1>

      <form onSubmit={onSubmit}>
        <fieldset style={fieldsetStyle}>
          <legend>타일 유형</legend>
          {TILE_TYPES.map((value) => (
            <label key={value} style={radioLabelStyle}>
              <input
                type="radio"
                name="tile_type"
                value={value}
                checked={tileType === value}
                onChange={(e) => setTileType(e.target.value)}
              />
              {TILE_TYPE_LABELS[value]}
            </label>
          ))}
        </fieldset>

        <fieldset style={fieldsetStyle}>
          <legend>메타데이터</legend>
          <label style={fieldRowStyle}>
            <span style={fieldLabelStyle}>타일셋 이름 *</span>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="예: 서울_정사영상_2024"
              required
              style={inputStyle}
            />
          </label>
          <label style={fieldRowStyle}>
            <span style={fieldLabelStyle}>원천 좌표계 (선택)</span>
            <input
              type="text"
              value={sourceCrs}
              onChange={(e) => setSourceCrs(e.target.value)}
              placeholder="예: EPSG:5186 (비우면 자동 감지)"
              style={inputStyle}
            />
          </label>
          <label style={fieldRowStyle}>
            <span style={fieldLabelStyle}>설명 (선택)</span>
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="원천 출처 등"
              style={inputStyle}
            />
          </label>
        </fieldset>

        <fieldset style={fieldsetStyle}>
          <legend>파일</legend>
          <UploadDropzone file={file} onFileSelected={setFile} />
        </fieldset>

        {mutation.isPending && (
          <div style={{ marginTop: 16 }}>
            <div style={{ fontSize: 13, marginBottom: 4 }}>
              업로드 중... {progress}%
            </div>
            <div style={progressTrackStyle}>
              <div
                style={{ ...progressBarStyle, width: `${progress}%` }}
              />
            </div>
          </div>
        )}

        {mutation.isError && (
          <p style={errorStyle}>
            업로드 실패: {extractErrorMessage(mutation.error)}
          </p>
        )}

        <button
          type="submit"
          disabled={!canSubmit}
          style={{
            ...submitButtonStyle,
            opacity: canSubmit ? 1 : 0.5,
            cursor: canSubmit ? 'pointer' : 'not-allowed',
          }}
        >
          {mutation.isPending ? '업로드 중...' : '빌드 시작'}
        </button>
      </form>
    </section>
  );
}

function extractErrorMessage(error) {
  if (!error) return '알 수 없는 오류';
  const detail = error.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail) {
    try {
      return JSON.stringify(detail);
    } catch {
      return String(detail);
    }
  }
  return error.message || '알 수 없는 오류';
}

const fieldsetStyle = {
  marginTop: 16,
  padding: 12,
  border: '1px solid #ddd',
  borderRadius: 4,
};

const radioLabelStyle = {
  display: 'block',
  margin: '4px 0',
};

const fieldRowStyle = {
  display: 'flex',
  alignItems: 'center',
  gap: 12,
  marginBottom: 8,
};

const fieldLabelStyle = {
  display: 'inline-block',
  width: 140,
  flexShrink: 0,
};

const inputStyle = {
  flex: 1,
  padding: '6px 8px',
  fontSize: 14,
  border: '1px solid #ccc',
  borderRadius: 4,
};

const progressTrackStyle = {
  width: '100%',
  height: 10,
  background: '#eee',
  borderRadius: 5,
  overflow: 'hidden',
};

const progressBarStyle = {
  height: '100%',
  background: '#0366d6',
  transition: 'width 0.15s',
};

const errorStyle = {
  marginTop: 12,
  padding: 12,
  background: '#fff1f0',
  border: '1px solid #ffa39e',
  borderRadius: 4,
  color: '#c00',
};

const submitButtonStyle = {
  marginTop: 16,
  padding: '8px 16px',
  fontSize: 14,
  border: '1px solid #0366d6',
  background: '#0366d6',
  color: '#fff',
  borderRadius: 4,
};
