import { useRef, useState, type RefObject } from 'react';
import type { SourcePickerHandle } from './SourceSelector';

export function useSourceMention(
  value: string, onChange: (value: string) => void,
  textarea: RefObject<HTMLTextAreaElement | null>, browseAnchor: RefObject<HTMLButtonElement | null>,
) {
  const [picker, setPicker] = useState<'mention' | 'browse' | null>(null);
  const [query, setQuery] = useState('');
  const [activeOptionId, setActiveOptionId] = useState<string>();
  const pickerRef = useRef<SourcePickerHandle>(null);
  const dismissed = useRef<number | null>(null);
  const mention = useRef<{ start: number; end: number } | null>(null);

  function updateMention(text: string, cursor: number) {
    const match = /(?:^|\s)@([^@\n]*)$/.exec(text.slice(0, cursor));
    if (!match) {
      mention.current = null;
      dismissed.current = null;
      setPicker(null);
      setQuery('');
      return;
    }
    const start = cursor - match[1].length - 1;
    mention.current = { start, end: cursor };
    setQuery(match[1]);
    setPicker(dismissed.current !== start ? 'mention' : null);
  }

  function closePicker(restoreFocus = false) {
    dismissed.current = mention.current?.start ?? null;
    setPicker(null);
    if (restoreFocus) (picker === 'browse' ? browseAnchor.current : textarea.current)?.focus({ preventScroll: true });
  }

  function openPicker() {
    mention.current = null;
    setQuery('');
    setPicker('browse');
  }

  function pickSource() {
    const range = mention.current;
    if (range) onChange(value.slice(0, range.start) + value.slice(range.end));
    mention.current = null;
    dismissed.current = null;
    setPicker(null);
    setQuery('');
    requestAnimationFrame(() => {
      textarea.current?.focus();
      if (range) textarea.current?.setSelectionRange(range.start, range.start);
    });
  }

  return { picker, query, setQuery, activeOptionId, setActiveOptionId, pickerRef, updateMention, closePicker, openPicker, pickSource };
}
