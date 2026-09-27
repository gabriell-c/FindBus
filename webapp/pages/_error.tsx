import NextError from 'next/error';
import type { NextPage } from 'next';

const CustomErrorComponent: NextPage<{ statusCode?: number }> = ({ statusCode }) => {
  return <NextError statusCode={statusCode ?? 500} />;
};

CustomErrorComponent.getInitialProps = async ({ res, err }) => {
  const statusCode = res?.statusCode ?? err?.statusCode ?? 500;
  return { statusCode };
};

export default CustomErrorComponent;
