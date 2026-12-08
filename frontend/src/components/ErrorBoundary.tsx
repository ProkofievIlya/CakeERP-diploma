import { Component, type ReactNode } from 'react';
import { t } from '../lib/i18n';

export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <div className="box warn">
          {t('Щось пішло не так: {{msg}}.', { msg: this.state.error.message })}{' '}
          <button type="button" className="link" onClick={() => this.setState({ error: null })}>
            {t('Спробувати ще раз')}
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
